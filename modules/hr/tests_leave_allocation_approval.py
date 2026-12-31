from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Company, Employee
from modules.approval_workflow.models import ApprovalAction, ApprovalInstance
from modules.approval_workflow.services import execute_registered_approval_action, pending_approval_for
from modules.organization.models import UserOrganizationAccess

from .models import LeaveAllocationRequest, LeaveBucket, LeaveMovement, LeaveType


class LeaveAllocationApprovalWorkflowTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.requester = User.objects.create_user("leave-alloc-requester", password="test-password-123")
        self.approver = User.objects.create_user("leave-alloc-approver", password="test-password-123")
        self.outsider = User.objects.create_user("leave-alloc-outsider", password="test-password-123")
        self.approver.groups.add(Group.objects.get(name="HR Manager"))
        self.company = Company.objects.create(code="LAR", name="Leave Allocation Company")
        self.employee = Employee.objects.create(
            company=self.company,
            user=self.requester,
            employee_id="LAR-001",
            name="Leave Allocation Employee",
            phone="100",
        )
        access = UserOrganizationAccess.objects.create(user=self.approver)
        access.companies.add(self.company)
        self.leave_type = LeaveType.objects.create(
            company=self.company,
            code="AL",
            name="Annual Leave",
            day_count_by=LeaveType.DayCountBy.CALENDAR_DAY,
            allow_additional_request_from_employee=True,
        )
        LeaveBucket.objects.create(
            employee=self.employee,
            leave_type=self.leave_type,
            year=timezone.localdate().year,
            original_days=10,
            start_valid_date=timezone.localdate(),
            expiry_date=date(timezone.localdate().year, 12, 31),
        )

    def _request(self, suffix):
        today = timezone.localdate()
        return LeaveAllocationRequest.objects.create(
            company=self.company,
            employee=self.employee,
            requested_by=self.requester,
            leave_type=self.leave_type,
            reason=f"Additional leave allocation {suffix}",
            start_date=today + timedelta(days=5),
            end_date=today + timedelta(days=6),
        )

    def _action(self, request, actor, action, reason=""):
        return execute_registered_approval_action(
            request,
            actor,
            entity="leave-allocation-requests",
            action=action,
            reason=reason,
        )

    def test_submit_and_final_approval_use_workflow_and_post_one_balance_credit(self):
        request = self._request("approved")
        submitted = self._action(request, self.requester, "submit")
        request.refresh_from_db()
        approval = pending_approval_for(request)

        self.assertEqual(request.status, LeaveAllocationRequest.Status.SUBMITTED)
        self.assertIsNotNone(approval)
        self.assertEqual(submitted.instance.pk, approval.pk)
        self.assertIn(self.approver.pk, approval.active_level["resolved_user_ids"])

        outcome = self._action(request, self.approver, "approve", "Policy reviewed")
        request.refresh_from_db()
        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.instance.status, ApprovalInstance.Status.APPROVED)
        self.assertEqual(request.status, LeaveAllocationRequest.Status.APPROVED)
        self.assertEqual(request.bucket.original_days, 2)
        self.assertEqual(LeaveMovement.objects.filter(allocation_request=request).count(), 1)
        self.assertEqual(
            request.bucket.source,
            LeaveBucket.Source.ADDITIONAL_REQUEST,
        )
        self.assertEqual(
            ApprovalAction.objects.filter(instance=outcome.instance, action=ApprovalAction.Action.APPROVE).count(),
            1,
        )

    def test_approval_workflow_rejects_non_approver_and_records_rejection(self):
        request = self._request("rejected")
        self._action(request, self.requester, "submit")

        with self.assertRaisesMessage(ValidationError, "not an approver"):
            self._action(request, self.outsider, "reject", "Not authorized")
        with self.assertRaisesMessage(ValidationError, "rejection reason is required"):
            self._action(request, self.approver, "reject")

        outcome = self._action(request, self.approver, "reject", "Does not meet policy")
        request.refresh_from_db()
        self.assertEqual(request.status, LeaveAllocationRequest.Status.REJECTED)
        self.assertEqual(outcome.instance.status, ApprovalInstance.Status.REJECTED)
        self.assertEqual(LeaveBucket.objects.filter(allocation_request=request).count(), 0)
        self.assertEqual(LeaveMovement.objects.filter(allocation_request=request).count(), 0)
