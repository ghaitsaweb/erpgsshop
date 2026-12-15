from django.db import migrations


def create_payroll_run_approval_workflow(apps, schema_editor):
    del schema_editor
    ContentType = apps.get_model("contenttypes", "ContentType")
    ApprovalWorkflow = apps.get_model("approval_workflow", "ApprovalWorkflow")
    ApprovalWorkflowPerimeter = apps.get_model("approval_workflow", "ApprovalWorkflowPerimeter")
    ApprovalRule = apps.get_model("approval_workflow", "ApprovalRule")
    ApprovalRuleLevel = apps.get_model("approval_workflow", "ApprovalRuleLevel")
    ApprovalRuleLevelAssignee = apps.get_model("approval_workflow", "ApprovalRuleLevelAssignee")

    content_type, _created = ContentType.objects.get_or_create(
        app_label="gsshop_hr",
        model="payrollrun",
    )
    perimeter_fields = ["company", "period", "net_amount"]
    description = "Payroll Runs require Payroll or HR approval before payslips are finalized."
    workflow, _created = ApprovalWorkflow.objects.get_or_create(
        content_type=content_type,
        defaults={
            "description": description,
            "status_field": "status",
            "primary_perimeter": perimeter_fields,
            "active": True,
        },
    )
    perimeter, _created = ApprovalWorkflowPerimeter.objects.get_or_create(
        workflow=workflow,
        name="Payroll Run",
        defaults={
            "perimeter_type": "primary",
            "field_names": perimeter_fields,
            "priority": 10,
        },
    )
    rule, _created = ApprovalRule.objects.get_or_create(
        name="Payroll Run Default",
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
            "notification_settings": {
                "submitted": True,
                "approved": True,
                "rejected": True,
                "cancelled": True,
            },
        },
    )
    level, _created = ApprovalRuleLevel.objects.get_or_create(
        rule=rule,
        sequence=10,
        defaults={
            "name": "Payroll Approval",
            "approval_type": "access_profile",
            "minimum_approvals": 1,
            "active": True,
        },
    )
    for sequence, group_name in enumerate(
        ("Payroll Admin", "HR Super User", "HR Manager", "HR Administrator"),
        start=10,
    ):
        ApprovalRuleLevelAssignee.objects.get_or_create(
            level=level,
            role="approver",
            source="group",
            group_name=group_name,
            defaults={"sequence": sequence, "active": True},
        )


class Migration(migrations.Migration):
    dependencies = [
        ("approval_workflow", "0010_leave_allocation_request_workflow"),
        ("gsshop_hr", "0066_compensation_payroll_lock"),
    ]

    operations = [
        migrations.RunPython(
            create_payroll_run_approval_workflow,
            migrations.RunPython.noop,
        ),
    ]
