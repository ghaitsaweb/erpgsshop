import django.db.models.deletion
import django.core.validators
import uuid
from django.conf import settings
from django.db import migrations, models


def create_manpower_requisition_approval_workflow(apps, schema_editor):
    del schema_editor
    ContentType = apps.get_model("contenttypes", "ContentType")
    ApprovalWorkflow = apps.get_model("approval_workflow", "ApprovalWorkflow")
    ApprovalWorkflowPerimeter = apps.get_model("approval_workflow", "ApprovalWorkflowPerimeter")
    ApprovalRule = apps.get_model("approval_workflow", "ApprovalRule")
    ApprovalRuleLevel = apps.get_model("approval_workflow", "ApprovalRuleLevel")
    ApprovalRuleLevelAssignee = apps.get_model("approval_workflow", "ApprovalRuleLevelAssignee")

    content_type, _created = ContentType.objects.get_or_create(
        app_label="gsshop_hr",
        model="manpowerrequisition",
    )
    perimeter_fields = ["company", "job_position", "requested_headcount", "expected_join_date"]
    description = "Manpower requisitions require HR approval before recruitment demand is opened."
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
        name="Manpower Requisition",
        defaults={
            "perimeter_type": "primary",
            "field_names": perimeter_fields,
            "priority": 10,
        },
    )
    rule, _created = ApprovalRule.objects.get_or_create(
        name="Manpower Requisition Default",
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
            "name": "Manpower Approval",
            "approval_type": "access_profile",
            "minimum_approvals": 1,
            "active": True,
        },
    )
    for sequence, group_name in enumerate(("HR Manager", "HR Administrator", "HR Super User"), start=10):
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
        ("gsshop_hr", "0077_recruitment_application_disposition"),
    ]

    operations = [
        migrations.CreateModel(
            name="ManpowerRequisition",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reference", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("request_type", models.CharField(choices=[("plan", "Planned Hiring"), ("replacement", "Replacement")], default="plan", max_length=16)),
                ("requested_headcount", models.PositiveIntegerField(default=1, validators=[django.core.validators.MinValueValidator(1)])),
                ("expected_join_date", models.DateField()),
                ("reason", models.TextField()),
                ("status", models.CharField(choices=[("draft", "Draft"), ("submitted", "Submitted"), ("approved", "Approved"), ("rejected", "Rejected"), ("cancelled", "Cancelled")], default="draft", max_length=16)),
                ("submitted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("decided_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("decision_note", models.TextField(blank=True, editable=False)),
                ("approver", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="approved_manpower_requisitions", to=settings.AUTH_USER_MODEL)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_requisitions", to="core.company")),
                ("department", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manpower_requisitions", to="gsshop_hr.department")),
                ("job_position", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_requisitions", to="gsshop_hr.jobposition")),
                ("requested_by", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manpower_requisitions", to=settings.AUTH_USER_MODEL)),
                ("source_application", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="source_manpower_requisitions", to="gsshop_hr.recruitmentapplication")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddIndex(
            model_name="manpowerrequisition",
            index=models.Index(fields=["company", "status", "expected_join_date"], name="hr_manpower_req_idx"),
        ),
        migrations.RunPython(create_manpower_requisition_approval_workflow, migrations.RunPython.noop),
    ]
