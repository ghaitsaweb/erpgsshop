import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


def backfill_recompute_identity(apps, schema_editor):
    Recompute = apps.get_model("gsshop_hr", "AttendanceRecompute")
    counters = {}
    batch = []
    rows = Recompute.objects.select_related("created_by").order_by(
        "company_id", "created_at", "pk"
    )
    for record in rows.iterator(chunk_size=500):
        requested_at = record.created_at or django.utils.timezone.now()
        key = (record.company_id, requested_at.year, requested_at.month)
        counters[key] = counters.get(key, 0) + 1
        record.reference = (
            f"RCA/{requested_at.year:04d}/{requested_at.month:02d}/{counters[key]:04d}"
        )
        record.requested_at = requested_at
        record.created_by_name = (
            record.created_by.get_full_name() or record.created_by.get_username()
        )
        if record.state == "ready":
            record.state = "ready_for_review"
        batch.append(record)
        if len(batch) == 500:
            Recompute.objects.bulk_update(
                batch,
                ["reference", "requested_at", "created_by_name", "state"],
                batch_size=500,
            )
            batch = []
    if batch:
        Recompute.objects.bulk_update(
            batch,
            ["reference", "requested_at", "created_by_name", "state"],
            batch_size=500,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0019_company_logo"),
        ("gsshop_hr", "0046_attendance_change_request_parity"),
        ("organization", "0002_recordorganizationscope"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RenameField(
            model_name="attendancerecompute",
            old_name="requested_by",
            new_name="created_by",
        ),
        migrations.RenameField(
            model_name="attendancerecompute",
            old_name="date_start",
            new_name="date_from",
        ),
        migrations.RenameField(
            model_name="attendancerecompute",
            old_name="date_end",
            new_name="date_to",
        ),
        migrations.RenameField(
            model_name="attendancerecompute",
            old_name="employee_count",
            new_name="estimated_employee_count",
        ),
        migrations.RenameField(
            model_name="attendancerecompute",
            old_name="status",
            new_name="state",
        ),
        migrations.RenameField(
            model_name="attendancerecompute",
            old_name="notes",
            new_name="reason",
        ),
        migrations.AlterModelOptions(
            name="attendancerecompute",
            options={"ordering": ["-requested_at", "-pk"]},
        ),
        migrations.AlterField(
            model_name="attendancerecompute",
            name="estimated_employee_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AlterField(
            model_name="attendancerecompute",
            name="state",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("queued", "Queued"),
                    ("processing", "Processing"),
                    ("ready_for_review", "Ready for Review"),
                    ("failed", "Failed"),
                    ("applied", "Applied"),
                    ("rejected", "Rejected"),
                ],
                default="draft",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="active",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="applied_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="applied_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="applied_attendance_recomputes",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="applied_by_name",
            field=models.CharField(blank=True, editable=False, max_length=255),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="applied_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="archived_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="attendance_recomputes",
                to="organization.branch",
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="created_by_name",
            field=models.CharField(blank=True, editable=False, max_length=255),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="departments",
            field=models.ManyToManyField(
                blank=True,
                related_name="attendance_recompute_logs",
                to="gsshop_hr.department",
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="employees",
            field=models.ManyToManyField(
                blank=True,
                related_name="attendance_recompute_logs",
                to="core.employee",
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="engine_version",
            field=models.CharField(blank=True, editable=False, max_length=50),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="error_message",
            field=models.TextField(blank=True, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="estimated_duration_label",
            field=models.CharField(blank=True, editable=False, max_length=50),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="estimated_raw_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="estimated_workday_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="failed_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="finished_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="force_rebuild",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="has_error",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="job_positions",
            field=models.ManyToManyField(
                blank=True,
                related_name="attendance_recompute_logs",
                to="gsshop_hr.jobposition",
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="processing_duration",
            field=models.DecimalField(
                decimal_places=3, default=0, editable=False, max_digits=12
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="progress_percentage",
            field=models.DecimalField(
                decimal_places=2, default=0, editable=False, max_digits=5
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="proposed_created_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="proposed_updated_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="recompute_mode",
            field=models.CharField(
                choices=[
                    ("safe", "Safe"),
                    ("retroactive", "Retroactive"),
                    ("full_rebuild", "Full Rebuild"),
                ],
                default="safe",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="reference",
            field=models.CharField(blank=True, max_length=50, verbose_name="Name"),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="requested_at",
            field=models.DateTimeField(default=django.utils.timezone.now, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="scope_type",
            field=models.CharField(
                choices=[
                    ("employee", "Employee"),
                    ("department", "Department"),
                    ("job_position", "Job Position"),
                    ("work_location", "Work Location"),
                ],
                default="employee",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="skipped_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="started_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="success_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="total_record",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="trigger_type",
            field=models.CharField(
                choices=[
                    ("manual", "Manual"),
                    ("schedule_change", "Schedule Change"),
                    ("payroll_compliance", "Payroll Compliance"),
                    ("overtime", "Overtime"),
                    ("leave_request", "Leave Request"),
                ],
                default="manual",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="unchanged_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="warning_message",
            field=models.TextField(blank=True, editable=False),
        ),
        migrations.AddField(
            model_name="attendancerecompute",
            name="work_locations",
            field=models.ManyToManyField(
                blank=True,
                related_name="attendance_recompute_logs",
                to="gsshop_hr.worklocation",
            ),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="applied_attendance",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="applied_recompute_transactions",
                to="core.attendance",
            ),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="changed_fields",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="duration_ms",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="excluded",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="is_applied",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="outcome",
            field=models.CharField(
                choices=[
                    ("created", "Created"),
                    ("updated", "Updated"),
                    ("unchanged", "Unchanged"),
                    ("skipped", "Skipped"),
                    ("failed", "Failed"),
                ],
                default="skipped",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="payroll_locked",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="previous_attendance",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="previous_recompute_transactions",
                to="core.attendance",
            ),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="previous_status",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="processing_note",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="processing_state",
            field=models.CharField(
                choices=[
                    ("success", "Success"),
                    ("failed", "Failed"),
                    ("skipped", "Skipped"),
                ],
                default="skipped",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="proposed_attendance_status",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="proposed_check_in",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="proposed_check_out",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="proposed_worked_hours",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=8),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="raw_attendance",
            field=models.ManyToManyField(
                blank=True,
                related_name="recompute_transactions",
                to="gsshop_hr.rawattendance",
            ),
        ),
        migrations.AddField(
            model_name="attendancerecomputetransaction",
            name="raw_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(backfill_recompute_identity, migrations.RunPython.noop),
        migrations.AddIndex(
            model_name="attendancerecompute",
            index=models.Index(
                fields=["company", "state", "-requested_at"],
                name="hr_recompute_state_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="attendancerecomputetransaction",
            index=models.Index(
                fields=["recompute", "processing_state", "outcome"],
                name="hr_recompute_line_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="attendancerecompute",
            constraint=models.UniqueConstraint(
                fields=("company", "reference"),
                name="unique_attendance_recompute_reference",
            ),
        ),
    ]
