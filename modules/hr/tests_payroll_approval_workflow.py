from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Company, Employee
from modules.approval_workflow.models import (
    ApprovalAction,
    ApprovalInstance,
    ApprovalRule,
    ApprovalWorkflow,
    ApprovalWorkflowPerimeter,
)
from modules.approval_workflow.services import execute_registered_approval_action
from modules.organization.models import UserOrganizationAccess

from .models import (
    ApprovalStatus,
    CompensationBenefit,
    ContractType,
    EmploymentContract,
    PayrollPeriod,
    PayrollRun,
    Payslip,
)


class PayrollRunApprovalWorkflowTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.requester = user_model.objects.create_user("payroll-requester")
        self.first_approver = user_model.objects.create_user("payroll-first-approver")
        self.final_approver = user_model.objects.create_user("payroll-final-approver")
        self.outsider = user_model.objects.create_user("payroll-outsider")
        self.company = Company.objects.create(code="PRA", name="Payroll Approval Company")
        payroll_admin = Group.objects.get(name="Payroll Admin")
        for user in (self.requester, self.first_approver, self.final_approver):
            user.groups.add(payroll_admin)
            access = UserOrganizationAccess.objects.create(user=user, all_branches=True)
            access.companies.add(self.company)
        self.today = timezone.localdate()
        self.period = PayrollPeriod.objects.create(
            company=self.company,
            name="Payroll Approval Period",
            date_start=self.today,
            date_end=self.today + timedelta(days=30),
            cutoff_date=self.today + timedelta(days=30),
            status=PayrollPeriod.Status.OPEN,
        )
        self.contract_type = ContractType.objects.create(
            company=self.company,
            code="permanent",
            name="Permanent",
        )
        content_type = ContentType.objects.get_for_model(PayrollRun)
        self.workflow, _created = ApprovalWorkflow.objects.get_or_create(
            content_type=content_type,
            defaults={
                "description": "Payroll Runs require final approval before payslips are finalized.",
                "status_field": "status",
                "primary_perimeter": ["company", "period", "net_amount"],
                "active": True,
            },
        )
        self.workflow.active = True
        self.workflow.save(update_fields=["active", "updated_at"])
        self.workflow.rules.all().delete()
        perimeter, _created = ApprovalWorkflowPerimeter.objects.get_or_create(
            workflow=self.workflow,
            name="Payroll Run",
            defaults={
                "perimeter_type": "primary",
                "field_names": ["company", "period", "net_amount"],
                "priority": 10,
            },
        )
        self.rule = ApprovalRule.objects.create(
            workflow=self.workflow,
            perimeter=perimeter,
            name="Payroll Run Test Approval",
            description="Two frozen payroll approval levels.",
            state=ApprovalRule.State.ASSOCIATED,
            priority=10,
            trigger_conditions=[],
            approval_levels=self._approval_levels(),
            use_relational_conditions=False,
            use_relational_levels=False,
            notification_settings={"submitted": True, "approved": True, "rejected": True},
        )

    def _approval_levels(self):
        return [
            {
                "name": "Payroll review",
                "user_ids": [self.first_approver.pk],
                "minimum_approvals": 1,
            },
            {
                "name": "Final payroll approval",
                "user_ids": [self.final_approver.pk],
                "minimum_approvals": 1,
            },
        ]

    def _run(self, suffix, employee_count=1):
        run = PayrollRun.objects.create(
            company=self.company,
            period=self.period,
            number=f"RUN-APPROVAL-{suffix}",
            status=PayrollRun.Status.GENERATED,
            employee_count=employee_count,
            generated_count=employee_count,
        )
        compensations = []
        payslips = []
        for index in range(employee_count):
            employee = Employee.objects.create(
                company=self.company,
                employee_id=f"PRA-{suffix}-{index}",
                name=f"Payroll Approval Employee {suffix} {index}",
                join_date=self.today,
            )
            contract = EmploymentContract.objects.create(
                employee=employee,
                number=f"PRA-CONTRACT-{suffix}-{index}",
                contract_type=self.contract_type,
                start_date=self.today,
                base_salary=Decimal("5000000"),
                status=EmploymentContract.Status.ACTIVE,
            )
            compensation = CompensationBenefit.objects.create(
                employee=employee,
                contract=contract,
                effective_date=self.today,
                basic_salary=contract.base_salary,
                status=ApprovalStatus.APPROVED,
            )
            payslip = Payslip.objects.create(
                employee=employee,
                contract=contract,
                payroll_run=run,
                compensation=compensation,
                number=f"PS-APPROVAL-{suffix}-{index}",
                period_start=self.period.date_start,
                period_end=self.period.date_end,
                basic_salary=compensation.basic_salary,
                status=Payslip.Status.GENERATED,
            )
            compensations.append(compensation)
            payslips.append(payslip)
        return run, compensations, payslips

    def _action(self, run, actor, action, reason=""):
        with (
            patch("modules.hr.payroll_hooks.run_payroll_extension_hooks"),
            patch("modules.hr.payroll_workflow.run_payroll_hook", return_value={}),
        ):
            return execute_registered_approval_action(
                run,
                actor,
                entity="payroll-runs",
                action=action,
                reason=reason,
            )

    def test_submit_freezes_approval_route_and_locks_generated_payslips(self):
        run, compensations, payslips = self._run("SUBMIT")

        outcome = self._action(run, self.requester, "submit")

        run.refresh_from_db()
        payslips[0].refresh_from_db()
        compensations[0].refresh_from_db()
        self.assertEqual(run.status, PayrollRun.Status.SUBMITTED)
        self.assertEqual(run.approval_status, "pending")
        self.assertEqual(outcome.instance.status, ApprovalInstance.Status.PENDING)
        self.assertEqual(outcome.instance.submitted_by, self.requester)
        self.assertEqual(outcome.instance.trigger_snapshot["company"], self.company.pk)
        self.assertEqual(
            outcome.instance.active_level["resolved_user_ids"],
            [self.first_approver.pk],
        )
        self.assertEqual(outcome.instance.actions.get().action, ApprovalAction.Action.SUBMIT)
        self.assertEqual(payslips[0].status, Payslip.Status.GENERATED)
        self.assertTrue(payslips[0].locked)
        self.assertIsNone(compensations[0].payroll_locked_at)

    def test_only_final_level_approval_finalizes_payroll_and_compensation(self):
        run, compensations, payslips = self._run("MULTILEVEL")
        submitted = self._action(run, self.requester, "submit")

        first = self._action(run, self.first_approver, "approve", "Payroll population reviewed")

        run.refresh_from_db()
        payslips[0].refresh_from_db()
        compensations[0].refresh_from_db()
        first.instance.refresh_from_db()
        self.assertTrue(first.advanced)
        self.assertFalse(first.completed)
        self.assertEqual(first.instance.current_level, 1)
        self.assertEqual(run.status, PayrollRun.Status.SUBMITTED)
        self.assertEqual(run.approval_status, "pending")
        self.assertEqual(payslips[0].status, Payslip.Status.GENERATED)
        self.assertIsNone(compensations[0].payroll_locked_at)

        final = self._action(run, self.final_approver, "approve", "Final payroll totals approved")

        run.refresh_from_db()
        payslips[0].refresh_from_db()
        compensations[0].refresh_from_db()
        final.instance.refresh_from_db()
        self.assertTrue(final.completed)
        self.assertFalse(final.advanced)
        self.assertEqual(final.instance.pk, submitted.instance.pk)
        self.assertEqual(final.instance.status, ApprovalInstance.Status.APPROVED)
        self.assertEqual(run.status, PayrollRun.Status.APPROVED)
        self.assertEqual(run.approval_status, "approved")
        self.assertEqual(payslips[0].status, Payslip.Status.FINALIZED)
        self.assertIsNotNone(compensations[0].payroll_locked_at)
        self.assertEqual(compensations[0].payroll_locked_by_run, run)

        with self.assertRaisesMessage(ValidationError, "no longer pending"):
            self._action(run, self.final_approver, "approve", "Stale repeated approval")
        self.assertEqual(ApprovalInstance.objects.filter(object_id=run.pk).count(), 1)

    def test_unauthorized_and_reasonless_rejection_are_blocked_then_recorded(self):
        run, compensations, payslips = self._run("REJECT")
        self._action(run, self.requester, "submit")

        with self.assertRaisesMessage(ValidationError, "not an approver"):
            self._action(run, self.outsider, "reject", "Should not be accepted")
        with self.assertRaisesMessage(ValidationError, "rejection reason is required"):
            self._action(run, self.first_approver, "reject")

        outcome = self._action(run, self.first_approver, "reject", "Incorrect payroll population")

        run.refresh_from_db()
        payslips[0].refresh_from_db()
        compensations[0].refresh_from_db()
        outcome.instance.refresh_from_db()
        self.assertEqual(outcome.instance.status, ApprovalInstance.Status.REJECTED)
        self.assertEqual(outcome.instance.rejection_reason, "Incorrect payroll population")
        self.assertEqual(run.status, PayrollRun.Status.REJECTED)
        self.assertEqual(run.approval_status, "rejected")
        self.assertEqual(run.approval_rejection_reason, "Incorrect payroll population")
        self.assertEqual(payslips[0].status, Payslip.Status.REJECTED)
        self.assertIsNone(compensations[0].payroll_locked_at)

    def test_missing_workflow_rolls_back_before_payroll_side_effects(self):
        run, _compensations, payslips = self._run("NO-WORKFLOW")
        self.workflow.active = False
        self.workflow.save(update_fields=["active", "updated_at"])

        with self.assertRaisesMessage(ValidationError, "No active Approval Workflow"):
            self._action(run, self.requester, "submit")

        run.refresh_from_db()
        payslips[0].refresh_from_db()
        self.assertEqual(run.status, PayrollRun.Status.GENERATED)
        self.assertEqual(run.approval_status, "not_required")
        self.assertFalse(payslips[0].locked)
        self.assertFalse(ApprovalInstance.objects.filter(object_id=run.pk).exists())

    def test_payroll_workspace_routes_submit_and_history_through_shared_engine(self):
        run, _compensations, _payslips = self._run("WORKSPACE")
        self.client.force_login(self.requester)
        edit_url = reverse("entity_edit", args=["payroll-runs", run.pk])
        submit_url = reverse("document_action", args=["payroll-runs", run.pk, "submit"])
        generated_page = self.client.get(edit_url)
        generated_html = generated_page.content.decode()
        generated_commandbar = generated_html.split("data-record-commandbar", 1)[1].split(
            "</header>", 1
        )[0]
        self.assertIn(submit_url, generated_commandbar)
        self.assertEqual(generated_html.count(submit_url), 1)

        response = self.client.post(submit_url)

        self.assertRedirects(
            response,
            edit_url,
            fetch_redirect_response=False,
        )
        run.refresh_from_db()
        approval = ApprovalInstance.objects.get(object_id=run.pk)
        self.assertEqual(run.status, PayrollRun.Status.SUBMITTED)
        self.assertEqual(approval.status, ApprovalInstance.Status.PENDING)

        self.client.force_login(self.first_approver)
        page = self.client.get(edit_url, {"tab": "approval"})
        html = page.content.decode()
        commandbar = html.split("data-record-commandbar", 1)[1].split("</header>", 1)[0]
        approve_url = reverse(
            "document_action", args=["payroll-runs", run.pk, "approve"]
        )
        reject_url = reverse(
            "document_action", args=["payroll-runs", run.pk, "reject"]
        )
        self.assertContains(page, "Approval Lines")
        self.assertContains(page, self.rule.name)
        self.assertContains(page, self.requester.username)
        self.assertIn(approve_url, commandbar)
        self.assertIn(reject_url, commandbar)
        self.assertEqual(html.count(approve_url), 1)
        self.assertEqual(html.count(reject_url), 1)

    def test_final_approval_query_count_does_not_grow_with_payslip_count(self):
        small, _small_compensations, _small_payslips = self._run(
            "SMALL", employee_count=2
        )
        large, _large_compensations, _large_payslips = self._run(
            "LARGE", employee_count=12
        )
        self._action(small, self.requester, "submit")
        self._action(large, self.requester, "submit")
        self._action(small, self.first_approver, "approve")
        self._action(large, self.first_approver, "approve")

        with CaptureQueriesContext(connection) as small_queries:
            self._action(small, self.final_approver, "approve")
        with CaptureQueriesContext(connection) as large_queries:
            self._action(large, self.final_approver, "approve")

        self.assertEqual(len(small_queries), len(large_queries))
