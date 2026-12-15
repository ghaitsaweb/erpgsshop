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


class FastSchemaDiscoverRunner(DiscoverRunner):
    def setup_databases(self, **kwargs):
        old_config = super().setup_databases(**kwargs)
        _seed_hr_approval_workflows()
        return old_config
