import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


def normalize_lifecycle_statuses(apps, schema_editor):
    for model_name in ("EmployeeOnboarding", "EmployeeOffboarding"):
        model = apps.get_model("gsshop_hr", model_name)
        model.objects.using(schema_editor.connection.alias).filter(status="approved").update(
            status="completed"
        )
        model.objects.using(schema_editor.connection.alias).filter(
            status__in=["rejected", "cancelled"]
        ).update(status="cancel")


def reverse_lifecycle_statuses(apps, schema_editor):
    for model_name in ("EmployeeOnboarding", "EmployeeOffboarding"):
        model = apps.get_model("gsshop_hr", model_name)
        model.objects.using(schema_editor.connection.alias).filter(status="completed").update(
            status="approved"
        )
        model.objects.using(schema_editor.connection.alias).filter(status="cancel").update(
            status="cancelled"
        )
        model.objects.using(schema_editor.connection.alias).filter(
            status__in=["confirm", "overdue"]
        ).update(status="submitted")


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0043_finalize_employment_contract_parity"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="employeechecklist",
            name="activity_type",
            field=models.CharField(
                choices=[("to_do", "To Do"), ("upload_document", "Upload Document")],
                default="to_do",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="employeechecklist",
            name="responsible_user",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="responsible_employee_checklists",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="employeelifecycletask",
            name="responsible_user",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="responsible_employee_lifecycle_tasks",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="employeeonboarding",
            name="end_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="employeeoffboarding",
            name="start_date",
            field=models.DateField(default=django.utils.timezone.localdate),
        ),
        migrations.AlterField(
            model_name="employeeonboarding",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("submitted", "Submitted"),
                    ("confirm", "On Going"),
                    ("overdue", "Overdue"),
                    ("completed", "Completed"),
                    ("cancel", "Cancelled"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="employeeoffboarding",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("submitted", "Submitted"),
                    ("confirm", "On Going"),
                    ("overdue", "Overdue"),
                    ("completed", "Completed"),
                    ("cancel", "Cancelled"),
                ],
                default="draft",
                max_length=16,
            ),
        ),
        migrations.RunPython(normalize_lifecycle_statuses, reverse_lifecycle_statuses),
        migrations.AddIndex(
            model_name="employeeonboarding",
            index=models.Index(
                fields=["status", "-start_date"],
                name="hr_onboarding_status_date_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="employeeoffboarding",
            index=models.Index(
                fields=["status", "-last_working_date"],
                name="hr_offboarding_status_date_idx",
            ),
        ),
    ]
