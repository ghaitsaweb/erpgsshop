import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def normalize_disciplinary_data(apps, schema_editor):
    DisciplinaryStage = apps.get_model("gsshop_hr", "DisciplinaryStage")
    EmployeeDisciplinary = apps.get_model("gsshop_hr", "EmployeeDisciplinary")

    for stage in DisciplinaryStage.objects.order_by("pk").iterator():
        level = max(int(stage.sequence or 0), 1)
        months = max(1, (int(stage.validity_days or 0) + 29) // 30) if stage.validity_days else 3
        DisciplinaryStage.objects.filter(pk=stage.pk).update(
            sequence=level,
            validity_months=months,
        )

    legacy_statuses = {
        "review": "confirmed",
        "decided": "confirmed",
        "closed": "expired",
    }
    for legacy, current in legacy_statuses.items():
        EmployeeDisciplinary.objects.filter(status=legacy).update(status=current)


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0039_employeedocument_parity"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="employeedisciplinary",
            options={"ordering": ["-incident_date", "-pk"]},
        ),
        migrations.AlterField(
            model_name="employeedisciplinary",
            name="reference",
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AlterField(
            model_name="employeedisciplinary",
            name="stage",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="cases",
                to="gsshop_hr.disciplinarystage",
            ),
        ),
        migrations.AlterField(
            model_name="employeedisciplinary",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("confirmed", "On Going"),
                    ("expired", "Expired"),
                    ("cancelled", "Cancelled"),
                    ("superseded", "Superseded"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="disciplinarystage",
            name="letter_content",
            field=models.TextField(
                blank=True,
                help_text=(
                    "Optional subject and body separated by ---. Supported variables include "
                    "{{employee.name}}, {{case.reference}}, {{case.incident_date}}, "
                    "{{case.expiry_date}}, {{case.violation}}, {{stage.name}}, and {{company.name}}."
                ),
            ),
        ),
        migrations.AddField(
            model_name="disciplinarystage",
            name="send_email",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="disciplinarystage",
            name="validity_months",
            field=models.PositiveIntegerField(default=3),
        ),
        migrations.AddField(
            model_name="employeedisciplinary",
            name="cancel_reason",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="employeedisciplinary",
            name="cancelled_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="employeedisciplinary",
            name="cancelled_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="cancelled_disciplinary_cases",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="employeedisciplinary",
            name="expiry_notified",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="employeedisciplinary",
            name="send_email_notification",
            field=models.BooleanField(
                default=False,
                help_text="Notify the employee and their supervisor when the case changes state.",
            ),
        ),
        migrations.AddField(
            model_name="employeedisciplinary",
            name="superseded_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="superseded_cases",
                to="gsshop_hr.employeedisciplinary",
            ),
        ),
        migrations.CreateModel(
            name="EmployeeDisciplinarySequence",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("year", models.PositiveIntegerField()),
                ("next_number", models.PositiveIntegerField(default=1)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="employee_disciplinary_sequences",
                        to="core.company",
                    ),
                ),
            ],
            options={"ordering": ["company__code", "year"]},
        ),
        migrations.CreateModel(
            name="EmployeeDisciplinaryHistory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("incident_date", models.DateField()),
                ("expiry_date", models.DateField(blank=True, null=True)),
                ("violation", models.CharField(max_length=160)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("draft", "Draft"),
                            ("confirmed", "On Going"),
                            ("expired", "Expired"),
                            ("cancelled", "Cancelled"),
                            ("superseded", "Superseded"),
                        ],
                        max_length=16,
                    ),
                ),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="employee_disciplinary_history_entries",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "disciplinary",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="history_entries",
                        to="gsshop_hr.employeedisciplinary",
                    ),
                ),
                (
                    "employee",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="disciplinary_history_entries",
                        to="core.employee",
                    ),
                ),
                (
                    "stage",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="history_entries",
                        to="gsshop_hr.disciplinarystage",
                    ),
                ),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.RunPython(normalize_disciplinary_data, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="disciplinarystage",
            constraint=models.CheckConstraint(
                condition=models.Q(("sequence__gt", 0)),
                name="disciplinary_stage_level_gt_zero",
            ),
        ),
        migrations.AddConstraint(
            model_name="disciplinarystage",
            constraint=models.CheckConstraint(
                condition=models.Q(("validity_months__gt", 0)),
                name="disciplinary_stage_validity_months_gt_zero",
            ),
        ),
        migrations.AddConstraint(
            model_name="employeedisciplinarysequence",
            constraint=models.UniqueConstraint(
                fields=("company", "year"),
                name="unique_employee_disciplinary_sequence",
            ),
        ),
        migrations.AddIndex(
            model_name="employeedisciplinary",
            index=models.Index(
                fields=["company", "status", "expiry_date", "id"],
                name="hr_disc_expiry_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="employeedisciplinary",
            index=models.Index(
                fields=["company", "employee", "status", "id"],
                name="hr_disc_employee_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="employeedisciplinaryhistory",
            index=models.Index(
                fields=["employee", "-created_at", "-id"],
                name="hr_disc_history_employee_idx",
            ),
        ),
    ]
