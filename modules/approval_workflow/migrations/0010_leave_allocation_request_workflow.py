from django.db import migrations


def create_leave_allocation_request_workflow(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    ApprovalWorkflow = apps.get_model("approval_workflow", "ApprovalWorkflow")
    ApprovalWorkflowPerimeter = apps.get_model("approval_workflow", "ApprovalWorkflowPerimeter")
    ApprovalRule = apps.get_model("approval_workflow", "ApprovalRule")
    ApprovalRuleLevel = apps.get_model("approval_workflow", "ApprovalRuleLevel")
    ApprovalRuleLevelAssignee = apps.get_model("approval_workflow", "ApprovalRuleLevelAssignee")

    content_type, _created = ContentType.objects.get_or_create(
        app_label="gsshop_hr", model="leaveallocationrequest"
    )
    primary_perimeter = ["employee", "leave_type", "start_date", "end_date"]
    description = "Additional leave allocation requests use the configured employee approval workflow."
    workflow, _created = ApprovalWorkflow.objects.get_or_create(
        content_type=content_type,
        defaults={
            "description": description,
            "status_field": "status",
            "primary_perimeter": primary_perimeter,
            "active": True,
        },
    )
    perimeter, _created = ApprovalWorkflowPerimeter.objects.get_or_create(
        workflow=workflow,
        name="Employee request",
        defaults={
            "perimeter_type": "primary",
            "field_names": primary_perimeter,
            "priority": 10,
        },
    )
    rule, _created = ApprovalRule.objects.get_or_create(
        name="Leave Allocation Request Default",
        defaults={
            "workflow": workflow,
            "perimeter": perimeter,
            "description": description,
            "state": "associated",
            "priority": 100,
            "trigger_conditions": [],
            "approval_levels": [],
            "use_relational_conditions": True,
            "use_relational_levels": True,
            "notification_settings": {"submitted": True, "approved": True, "rejected": True, "cancelled": True},
        },
    )
    level, _created = ApprovalRuleLevel.objects.get_or_create(
        rule=rule,
        sequence=10,
        defaults={
            "name": "HR or Direct Supervisor",
            "approval_type": "access_profile",
            "minimum_approvals": 1,
            "active": True,
        },
    )
    for sequence, group_name in enumerate(["HR Super User", "HR Manager", "HR Administrator"], start=10):
        ApprovalRuleLevelAssignee.objects.get_or_create(
            level=level,
            role="approver",
            source="group",
            group_name=group_name,
            defaults={"sequence": sequence, "active": True},
        )
    ApprovalRuleLevelAssignee.objects.get_or_create(
        level=level,
        role="approver",
        source="record_supervisor",
        defaults={"sequence": 50, "active": True},
    )


class Migration(migrations.Migration):

    dependencies = [
        ("approval_workflow", "0009_sale_order_workflow"),
        ("gsshop_hr", "0060_leave_allocation_requests"),
    ]

    operations = [
        migrations.RunPython(create_leave_allocation_request_workflow, migrations.RunPython.noop),
    ]
