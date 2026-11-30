import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def backfill_attendance_change_request_identity(apps, schema_editor):
    attendance_change_request = apps.get_model("gsshop_hr", "AttendanceChangeRequest")
    alias = schema_editor.connection.alias
    last_pk = 0
    while True:
        rows = list(
            attendance_change_request.objects.using(alias)
            .filter(pk__gt=last_pk)
            .select_related("employee")
            .order_by("pk")[:500]
        )
        if not rows:
            break
        for row in rows:
            row.reference = f"ACR/{row.pk:05d}"
            row.company_id = row.employee.company_id
            if row.status == "approved" and row.approver_id:
                row.approved_by_id = row.approver_id
                row.approved_at = row.updated_at
            elif row.status == "rejected" and row.approver_id:
                row.rejected_by_id = row.approver_id
                row.rejected_at = row.updated_at
        attendance_change_request.objects.using(alias).bulk_update(
            rows,
            [
                "reference",
                "company",
                "approved_by",
                "approved_at",
                "rejected_by",
                "rejected_at",
            ],
            batch_size=500,
        )
        last_pk = rows[-1].pk


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0045_complete_onboarding_offboarding_parity"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="hrsetting",
            name="attendance_change_attachment",
            field=models.BooleanField(
                default=False,
                help_text="Require evidence on every corrected Attendance Change Request line.",
            ),
        ),
        migrations.AddField(
            model_name="hrsetting",
            name="attendance_change_past_date_limit",
            field=models.PositiveIntegerField(
                default=0,
                help_text="Maximum age in days for an Attendance Change Request; zero disables the limit.",
            ),
        ),
        migrations.AddField(
            model_name="attendancechangerequest",
            name="approved_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="attendancechangerequest",
            name="approved_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="approved_attendance_changes",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="attendancechangerequest",
            name="company",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="attendance_change_requests",
                to="core.company",
            ),
        ),
        migrations.AddField(
            model_name="attendancechangerequest",
            name="reference",
            field=models.CharField(
                blank=True,
                editable=False,
                max_length=64,
                null=True,
                unique=True,
            ),
        ),
        migrations.AddField(
            model_name="attendancechangerequest",
            name="rejected_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="attendancechangerequest",
            name="rejected_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="rejected_attendance_changes",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="attendancechangerequest",
            name="rejection_reason",
            field=models.TextField(blank=True, editable=False),
        ),
        migrations.AddField(
            model_name="attendancechangerequest",
            name="requester",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="requested_attendance_changes",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="attendancechangerequest",
            name="submitted_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="attendancechangerequestline",
            name="attachment_content",
            field=models.BinaryField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="attendancechangerequestline",
            name="attachment_content_type",
            field=models.CharField(blank=True, editable=False, max_length=120),
        ),
        migrations.AddField(
            model_name="attendancechangerequestline",
            name="attachment_name",
            field=models.CharField(blank=True, editable=False, max_length=255),
        ),
        migrations.AddField(
            model_name="attendancechangerequestline",
            name="line_reason",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="attendancechangerequestline",
            name="schedule_display",
            field=models.CharField(blank=True, editable=False, max_length=255),
        ),
        migrations.RunPython(
            backfill_attendance_change_request_identity,
            migrations.RunPython.noop,
        ),
    ]
