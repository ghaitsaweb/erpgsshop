import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


def create_ptkp_change_approval_workflow(apps, schema_editor):
    del schema_editor
    ContentType = apps.get_model("contenttypes", "ContentType")
    ApprovalWorkflow = apps.get_model("approval_workflow", "ApprovalWorkflow")
    ApprovalWorkflowPerimeter = apps.get_model("approval_workflow", "ApprovalWorkflowPerimeter")
    ApprovalRule = apps.get_model("approval_workflow", "ApprovalRule")
    ApprovalRuleLevel = apps.get_model("approval_workflow", "ApprovalRuleLevel")
    ApprovalRuleLevelAssignee = apps.get_model("approval_workflow", "ApprovalRuleLevelAssignee")

    content_type, _created = ContentType.objects.get_or_create(
        app_label="gs_hr_id",
        model="ptkpchangestatus",
    )
    perimeter_fields = ["company", "employee", "hr_year", "new_ptkp", "status"]
    description = "PTKP changes require HR Manager or HR Administrator approval before their effective year."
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
        name="PTKP Change Status",
        defaults={
            "perimeter_type": "primary",
            "field_names": perimeter_fields,
            "priority": 10,
        },
    )
    rule, _created = ApprovalRule.objects.get_or_create(
        name="PTKP Change Status Approval",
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
            "name": "PTKP Approval",
            "approval_type": "access_profile",
            "minimum_approvals": 1,
            "active": True,
        },
    )
    for sequence, group_name in enumerate(("HR Manager", "HR Administrator"), start=10):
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
        ("gs_hr_id", "0009_payroll_bank_transfer"),
        ("gsshop_hr", "0065_seed_hmx_payslip_types"),
    ]

    operations = [
        migrations.CreateModel(
            name="PTKPChangeStatusSequence",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("year", models.PositiveSmallIntegerField()),
                (
                    "month",
                    models.PositiveSmallIntegerField(
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(12),
                        ]
                    ),
                ),
                ("next_number", models.PositiveBigIntegerField(default=1)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="indonesia_ptkp_change_sequences",
                        to="core.company",
                    ),
                ),
            ],
            options={
                "ordering": ["company__code", "year", "month"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("company", "year", "month"),
                        name="gs_hr_id_unique_ptkp_change_sequence",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="PTKPChangeStatus",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reference", models.CharField(db_index=True, editable=False, max_length=64, unique=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("draft", "Draft"),
                            ("to_approve", "To Approve"),
                            ("waiting_update", "Waiting Update"),
                            ("updated", "Updated"),
                            ("rejected", "Rejected"),
                        ],
                        db_index=True,
                        default="draft",
                        editable=False,
                        max_length=16,
                    ),
                ),
                ("rejection_reason", models.TextField(blank=True, editable=False)),
                (
                    "company",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="indonesia_ptkp_change_statuses",
                        to="core.company",
                    ),
                ),
                (
                    "current_ptkp",
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="previous_change_statuses",
                        to="gs_hr_id.taxptkp",
                    ),
                ),
                (
                    "employee",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="indonesia_ptkp_change_statuses",
                        to="core.employee",
                    ),
                ),
                (
                    "hr_year",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="indonesia_ptkp_change_statuses",
                        to="gsshop_hr.hryear",
                    ),
                ),
                (
                    "new_ptkp",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="requested_change_statuses",
                        to="gs_hr_id.taxptkp",
                    ),
                ),
            ],
            options={
                "ordering": ["-pk"],
                "indexes": [
                    models.Index(
                        fields=["company", "status", "hr_year"],
                        name="gs_hr_id_ptkp_due_idx",
                    ),
                    models.Index(
                        fields=["employee", "status"],
                        name="gs_hr_id_ptkp_employee_idx",
                    ),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("employee", "hr_year"),
                        name="gs_hr_id_unique_employee_ptkp_change_year",
                    ),
                ],
            },
        ),
        migrations.RunPython(
            create_ptkp_change_approval_workflow,
            migrations.RunPython.noop,
        ),
    ]
