from django.contrib.contenttypes.models import ContentType
from django.test.runner import DiscoverRunner


def _seed_hr_approval_workflows():
    """Mirror production defaults for migration-free focused tests."""
    from modules.approval_workflow.models import (
        ApprovalRule,
        ApprovalWorkflow,
        ApprovalWorkflowPerimeter,
    )
    from modules.hr.models import (
        EmployeeChangeRequest,
        LeaveAllocationRequest,
        LeaveRequest,
        PayrollRun,
    )

    content_type = ContentType.objects.get_for_model(EmployeeChangeRequest)
    workflow, _created = ApprovalWorkflow.objects.get_or_create(
        content_type=content_type,
        defaults={
            "description": "Employee profile changes with immutable submission snapshots.",
            "status_field": "status",
            "primary_perimeter": ["employee", "effective_date"],
            "optional_perimeters": [
                {"name": "Changed field", "field_names": ["field_name"], "is_override": True},
            ],
            "active": True,
        },
    )
    perimeter, _created = ApprovalWorkflowPerimeter.objects.get_or_create(
        workflow=workflow,
        name="Employee and effective date",
        defaults={
            "perimeter_type": "primary",
            "field_names": ["employee", "effective_date"],
            "priority": 10,
        },
    )
    ApprovalRule.objects.get_or_create(
        name="Employee Change Request Default",
        defaults={
            "workflow": workflow,
            "perimeter": perimeter,
            "description": "One active layer for HR authorities or the employee's direct supervisor.",
            "state": "associated",
            "priority": 100,
            "trigger_conditions": [],
            "approval_levels": [
                {
                    "name": "HR or Direct Supervisor",
                    "minimum_approvals": 1,
                    "approvers": [
                        {
                            "type": "group",
                            "group_names": ["HR Super User", "HR Manager", "HR Administrator"],
                        },
                        {"type": "record_supervisor"},
                    ],
                }
            ],
            # The production migration converts this JSON to relational lines.
            # Keeping the stable fallback avoids duplicating that migration here.
            "use_relational_conditions": False,
            "use_relational_levels": False,
            "require_approve_reason": False,
            "notification_settings": {"submitted": True, "approved": True, "rejected": True},
        },
    )

    for model, name, primary_fields in (
        (LeaveRequest, "Leave Request Default", ["employee", "leave_type_record", "start_date", "end_date"]),
        (
            LeaveAllocationRequest,
            "Leave Allocation Request Default",
            ["employee", "leave_type", "start_date", "end_date"],
        ),
    ):
        content_type = ContentType.objects.get_for_model(model)
        workflow, _created = ApprovalWorkflow.objects.get_or_create(
            content_type=content_type,
            defaults={
                "description": f"{name} uses the configured employee approval workflow.",
                "status_field": "status",
                "primary_perimeter": primary_fields,
                "active": True,
            },
        )
        perimeter, _created = ApprovalWorkflowPerimeter.objects.get_or_create(
            workflow=workflow,
            name="Employee request",
            defaults={
                "perimeter_type": "primary",
                "field_names": primary_fields,
                "priority": 10,
            },
        )
        ApprovalRule.objects.get_or_create(
            name=name,
            defaults={
                "workflow": workflow,
                "perimeter": perimeter,
                "description": f"{name} uses the configured employee approval workflow.",
                "state": "associated",
                "priority": 100,
                "trigger_conditions": [],
                "approval_levels": [
                    {
                        "name": "HR or Direct Supervisor",
                        "minimum_approvals": 1,
                        "approvers": [
                            {"type": "group", "group_names": ["HR Super User", "HR Manager", "HR Administrator"]},
                            {"type": "record_supervisor"},
                        ],
                    }
                ],
                "use_relational_conditions": False,
                "use_relational_levels": False,
                "require_approve_reason": False,
                "notification_settings": {"submitted": True, "approved": True, "rejected": True},
            },
        )

    content_type = ContentType.objects.get_for_model(PayrollRun)
    workflow, _created = ApprovalWorkflow.objects.get_or_create(
        content_type=content_type,
        defaults={
            "description": "Payroll Runs require final approval before payslips are finalized.",
            "status_field": "status",
            "primary_perimeter": ["company", "period", "net_amount"],
            "active": True,
        },
    )
    perimeter, _created = ApprovalWorkflowPerimeter.objects.get_or_create(
        workflow=workflow,
        name="Payroll Run",
        defaults={
            "perimeter_type": "primary",
            "field_names": ["company", "period", "net_amount"],
            "priority": 10,
        },
    )
    ApprovalRule.objects.get_or_create(
        name="Payroll Run Default",
        defaults={
            "workflow": workflow,
            "perimeter": perimeter,
            "description": "Payroll Runs require Payroll or HR approval before finalization.",
            "state": "associated",
            "priority": 100,
            "trigger_conditions": [],
            "approval_levels": [
                {
                    "name": "Payroll Approval",
                    "minimum_approvals": 1,
                    "approvers": [
                        {
                            "type": "group",
                            "group_names": [
                                "Payroll Admin",
                                "HR Super User",
                                "HR Manager",
                                "HR Administrator",
                            ],
                        },
                    ],
                },
            ],
            "use_relational_conditions": False,
            "use_relational_levels": False,
            "require_approve_reason": False,
            "notification_settings": {"submitted": True, "approved": True, "rejected": True},
        },
    )


def _seed_sales_approval_workflow():
    """Mirror the production Sales approval migration for migration-free tests."""
    from core.models import SaleOrder
    from modules.approval_workflow.models import (
        ApprovalRule,
        ApprovalWorkflow,
        ApprovalWorkflowPerimeter,
    )

    content_type = ContentType.objects.get_for_model(SaleOrder)
    workflow, _created = ApprovalWorkflow.objects.get_or_create(
        content_type=content_type,
        defaults={
            "description": "HMX-compatible Sales quotation approval.",
            "status_field": "status",
            "primary_perimeter": ["company", "customer", "total"],
            "active": True,
        },
    )
    perimeter, _created = ApprovalWorkflowPerimeter.objects.get_or_create(
        workflow=workflow,
        name="Sales company, customer, and value",
        defaults={
            "perimeter_type": "primary",
            "field_names": ["company", "customer", "total"],
            "priority": 10,
        },
    )
    ApprovalRule.objects.get_or_create(
        name="Sales Order Default",
        defaults={
            "workflow": workflow,
            "perimeter": perimeter,
            "description": "Sales quotations approved by Sales management.",
            "state": "associated",
            "priority": 100,
            "trigger_conditions": [],
            "approval_levels": [
                {
                    "name": "Sales Management",
                    "minimum_approvals": 1,
                    "approvers": [
                        {
                            "type": "group",
                            "group_names": [
                                "Sales Super User",
                                "Sales Manager",
                                "Sales Administrator",
                            ],
                        },
                    ],
                },
            ],
            "use_relational_conditions": False,
            "use_relational_levels": False,
            "require_approve_reason": False,
            "notification_settings": {"submitted": True, "approved": True, "rejected": True},
        },
    )


def _seed_purchase_approval_workflows():
    """Mirror the Purchase approval migration for migration-free tests."""
    from core.models import PurchaseOrder
    from modules.approval_workflow.models import (
        ApprovalRule,
        ApprovalRuleLevel,
        ApprovalRuleLevelAssignee,
        ApprovalWorkflow,
        ApprovalWorkflowPerimeter,
    )
    from modules.purchase import models as purchase_models

    specs = (
        (PurchaseOrder, "Purchase Order Default", ["company", "vendor", "total"]),
        (purchase_models.VendorProfile, "Purchase Vendor Default", ["company", "partner", "category"]),
        (purchase_models.VendorPricelist, "Vendor Pricelist Default", ["company", "vendor"]),
        (
            purchase_models.VendorPricelistAmendment,
            "Vendor Pricelist Amendment Default",
            ["pricelist.company", "pricelist.vendor"],
        ),
        (purchase_models.BlanketOrder, "Blanket Order Default", ["company", "vendor", "agreement_value"]),
        (
            purchase_models.PurchaseRequest,
            "Purchase Request Default",
            ["company", "requestor"],
            ("Purchase Manager", "Purchase Requestor Manager"),
        ),
        (
            purchase_models.VendorPerformanceEvaluation,
            "Vendor Performance Evaluation Default",
            ["company", "vendor", "template"],
        ),
        (
            purchase_models.PurchaseKPITarget,
            "Purchase KPI Target Default",
            ["company", "team", "buyer", "target_value"],
        ),
        (
            purchase_models.PurchaseTender,
            "Tender Decision Default",
            ["company", "award_strategy", "budget_amount"],
        ),
    )

    for spec in specs:
        model, rule_name, perimeter_fields, *group_spec = spec
        group_names = group_spec[0] if group_spec else ("Purchase Manager",)
        content_type = ContentType.objects.get_for_model(model)
        workflow, _created = ApprovalWorkflow.objects.get_or_create(
            content_type=content_type,
            defaults={
                "description": f"HMX-compatible {model._meta.verbose_name.title()} approval.",
                "status_field": "status",
                "primary_perimeter": perimeter_fields,
                "active": True,
            },
        )
        perimeter, _created = ApprovalWorkflowPerimeter.objects.get_or_create(
            workflow=workflow,
            perimeter_type="primary",
            defaults={
                "name": f"{model._meta.verbose_name.title()} approval perimeter",
                "field_names": perimeter_fields,
                "priority": 10,
            },
        )
        rule, _created = ApprovalRule.objects.get_or_create(
            name=rule_name,
            defaults={
                "workflow": workflow,
                "perimeter": perimeter,
                "description": f"HMX-compatible {model._meta.verbose_name.title()} approval.",
                "state": "associated",
                "priority": 100,
                "trigger_conditions": [],
                "approval_levels": [],
                "use_relational_conditions": True,
                "use_relational_levels": True,
                "require_approve_reason": False,
                "notification_settings": {"submitted": True, "approved": True, "rejected": True},
            },
        )
        level, _created = ApprovalRuleLevel.objects.get_or_create(
            rule=rule,
            sequence=10,
            defaults={
                "name": "Team Purchase",
                "approval_type": "access_profile",
                "minimum_approvals": 1,
                "active": True,
            },
        )
        for sequence, group_name in enumerate(group_names, start=1):
            ApprovalRuleLevelAssignee.objects.get_or_create(
                level=level,
                role="approver",
                source="group",
                group_name=group_name,
                defaults={"sequence": sequence * 10, "active": True},
            )


class FastSchemaDiscoverRunner(DiscoverRunner):
    def setup_databases(self, **kwargs):
        old_config = super().setup_databases(**kwargs)
        _seed_hr_approval_workflows()
        _seed_sales_approval_workflow()
        _seed_purchase_approval_workflows()
        return old_config
