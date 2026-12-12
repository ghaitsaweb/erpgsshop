from django.db import migrations, models


def classify_default_attendance_statuses(apps, schema_editor):
    Status = apps.get_model("gsshop_hr", "AttendanceStatusDefinition")
    database = schema_editor.connection.alias
    Status.objects.using(database).filter(
        code__in=["PRESENT", "LATE", "OVERTIME", "MISSING_CHECKOUT"],
        analysis_category="",
    ).update(analysis_category="work")
    Status.objects.using(database).filter(
        code="ABSENT",
        analysis_category="",
    ).update(analysis_category="absence")


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0053_overtime_payroll_parity"),
    ]

    operations = [
        migrations.AddField(
            model_name="attendancestatusdefinition",
            name="analysis_category",
            field=models.CharField(
                blank=True,
                choices=[
                    ("work", "Work"),
                    ("leave", "Leave"),
                    ("absence", "Absence"),
                    ("day_off", "Day Off"),
                    ("travel", "Travel"),
                ],
                max_length=16,
            ),
        ),
        migrations.RunPython(classify_default_attendance_statuses, migrations.RunPython.noop),
    ]
