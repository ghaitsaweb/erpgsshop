from django.db import migrations, models


def backfill_processing_state(apps, schema_editor):
    RawAttendance = apps.get_model("gsshop_hr", "RawAttendance")
    database = schema_editor.connection.alias
    RawAttendance.objects.using(database).filter(processed=True).update(state="processed")
    RawAttendance.objects.using(database).filter(
        processed=False,
    ).exclude(processing_error="").update(state="failed")


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0054_attendance_status_analysis_category"),
    ]

    operations = [
        migrations.AddField(
            model_name="rawattendance",
            name="state",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("processing", "Processing"),
                    ("processed", "Processed"),
                    ("failed", "Failed"),
                ],
                db_index=True,
                default="pending",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="rawattendance",
            name="processing_started_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="rawattendance",
            name="retry_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="rawattendance",
            name="last_processed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="rawattendance",
            name="last_error_code",
            field=models.CharField(blank=True, max_length=80),
        ),
        migrations.AlterField(
            model_name="rawattendance",
            name="approval_status",
            field=models.CharField(
                choices=[
                    ("not_required", "Not Required"),
                    ("approved", "Approved"),
                    ("pending", "Pending Approval"),
                    ("rejected", "Rejected"),
                ],
                default="approved",
                max_length=16,
            ),
        ),
        migrations.RunPython(backfill_processing_state, migrations.RunPython.noop),
    ]
