from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models
from django.db.models import Count, Q


BACKFILL_BATCH_SIZE = 500


def backfill_fractional_progress(apps, schema_editor):
    LifecycleTask = apps.get_model("gsshop_hr", "EmployeeLifecycleTask")
    for model_name, relation_field in (
        ("EmployeeOnboarding", "onboarding_id"),
        ("EmployeeOffboarding", "offboarding_id"),
    ):
        Process = apps.get_model("gsshop_hr", model_name)
        grouped = (
            LifecycleTask.objects.exclude(**{f"{relation_field}__isnull": True})
            .values(relation_field)
            .annotate(
                total=Count("pk"),
                completed=Count("pk", filter=Q(status="completed")),
            )
            .order_by(relation_field)
        )
        batch = []
        for row in grouped.iterator(chunk_size=BACKFILL_BATCH_SIZE):
            batch.append(
                Process(
                    pk=row[relation_field],
                    progress=row["completed"] * 100 / row["total"],
                )
            )
            if len(batch) == BACKFILL_BATCH_SIZE:
                Process.objects.bulk_update(
                    batch,
                    ["progress"],
                    batch_size=BACKFILL_BATCH_SIZE,
                )
                batch = []
        if batch:
            Process.objects.bulk_update(
                batch,
                ["progress"],
                batch_size=BACKFILL_BATCH_SIZE,
            )


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0048_attendance_biometric_gps_parity"),
    ]

    operations = [
        migrations.AlterField(
            model_name="employeeonboarding",
            name="progress",
            field=models.FloatField(
                default=0.0,
                validators=[MinValueValidator(0), MaxValueValidator(100)],
            ),
        ),
        migrations.AlterField(
            model_name="employeeoffboarding",
            name="progress",
            field=models.FloatField(
                default=0.0,
                validators=[MinValueValidator(0), MaxValueValidator(100)],
            ),
        ),
        migrations.RunPython(backfill_fractional_progress, migrations.RunPython.noop),
    ]
