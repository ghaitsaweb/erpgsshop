import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def create_manpower_plan_approval_workflow(apps, schema_editor):
    del schema_editor
    ContentType = apps.get_model("contenttypes", "ContentType")
    ApprovalWorkflow = apps.get_model("approval_workflow", "ApprovalWorkflow")
    ApprovalWorkflowPerimeter = apps.get_model("approval_workflow", "ApprovalWorkflowPerimeter")
    ApprovalRule = apps.get_model("approval_workflow", "ApprovalRule")
    ApprovalRuleLevel = apps.get_model("approval_workflow", "ApprovalRuleLevel")
    ApprovalRuleLevelAssignee = apps.get_model("approval_workflow", "ApprovalRuleLevelAssignee")

    content_type, _created = ContentType.objects.get_or_create(
        app_label="gsshop_hr",
        model="manpowerplan",
    )
    perimeter_fields = ["company", "planning_year", "planning_period"]
    description = "Manpower plans require HR approval before their headcount demand is used."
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
        name="Manpower Plan",
        defaults={
            "perimeter_type": "primary",
            "field_names": perimeter_fields,
            "priority": 10,
        },
    )
    rule, _created = ApprovalRule.objects.get_or_create(
        name="Manpower Plan Default",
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
            "name": "Manpower Plan Approval",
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
        ("gsshop_hr", "0078_manpower_requisition_approval"),
    ]

    operations = [
        migrations.CreateModel(
            name="ManpowerPlanPeriod",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=128)),
                ("start_date", models.DateField()),
                ("end_date", models.DateField()),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_plan_periods", to="core.company")),
                ("planning_year", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_plan_periods", to="gsshop_hr.hryear")),
            ],
            options={"ordering": ["-start_date", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="manpowerplanperiod",
            constraint=models.UniqueConstraint(fields=("company", "planning_year", "start_date", "end_date"), name="unique_manpower_plan_period"),
        ),
        migrations.CreateModel(
            name="ManpowerPlan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=128)),
                ("notes", models.TextField(blank=True)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("submitted", "Submitted"), ("approved", "Approved"), ("rejected", "Rejected"), ("cancelled", "Cancelled")], default="draft", max_length=16)),
                ("submitted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("decided_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("decision_note", models.TextField(blank=True, editable=False)),
                ("approver", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="approved_manpower_plans", to=settings.AUTH_USER_MODEL)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_plans", to="core.company")),
                ("planning_period", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_plans", to="gsshop_hr.manpowerplanperiod")),
                ("planning_year", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_plans", to="gsshop_hr.hryear")),
                ("requested_by", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manpower_plans", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-planning_year", "-created_at", "-pk"]},
        ),
        migrations.AddIndex(
            model_name="manpowerplan",
            index=models.Index(fields=["company", "planning_year", "status"], name="hr_manpower_plan_idx"),
        ),
        migrations.CreateModel(
            name="ManpowerPlanLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("planned_add", models.PositiveIntegerField(default=0)),
                ("planned_replace", models.PositiveIntegerField(default=0)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_plan_lines", to="core.company")),
                ("department", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manpower_plan_lines", to="gsshop_hr.department")),
                ("job_position", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manpower_plan_lines", to="gsshop_hr.jobposition")),
                ("plan", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gsshop_hr.manpowerplan")),
            ],
            options={"ordering": ["plan_id", "department_id", "job_position_id", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="manpowerplanline",
            constraint=models.UniqueConstraint(fields=("plan", "department", "job_position"), name="unique_manpower_plan_line_scope"),
        ),
        migrations.AddIndex(
            model_name="manpowerplanline",
            index=models.Index(fields=["company", "plan"], name="hr_manpower_plan_line_idx"),
        ),
        migrations.RunPython(create_manpower_plan_approval_workflow, migrations.RunPython.noop),
    ]
