from django.contrib.contenttypes.models import ContentType
from django.test.runner import DiscoverRunner


def _seed_employee_change_request_workflow():
    """Mirror the production data migration for migration-free focused tests."""
    from modules.approval_workflow.models import (
        ApprovalRule,
        ApprovalWorkflow,
        ApprovalWorkflowPerimeter,
    )
    from modules.hr.models import EmployeeChangeRequest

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


class FastSchemaDiscoverRunner(DiscoverRunner):
    def setup_databases(self, **kwargs):
        old_config = super().setup_databases(**kwargs)
        _seed_employee_change_request_workflow()
        return old_config
