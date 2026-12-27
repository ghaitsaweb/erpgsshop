import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def backfill_live_tracking_company(apps, schema_editor):
    LiveTrackingSession = apps.get_model("gsshop_hr", "LiveTrackingSession")
    batch = []
    for session in (
        LiveTrackingSession.objects.filter(company__isnull=True)
        .select_related("employee")
        .iterator(chunk_size=500)
    ):
        session.company_id = session.employee.company_id
        batch.append(session)
        if len(batch) >= 500:
            LiveTrackingSession.objects.bulk_update(batch, ["company"], batch_size=500)
            batch = []
    if batch:
        LiveTrackingSession.objects.bulk_update(batch, ["company"], batch_size=500)


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0067_payroll_run_approval_workflow"),
    ]

    operations = [
        migrations.CreateModel(
            name="LiveTrackingPolicy",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=120)),
                ("active", models.BooleanField(default=True)),
                ("require_active_attendance", models.BooleanField(default=True)),
                ("require_purpose", models.BooleanField(default=True)),
                ("auto_stop_on_checkout", models.BooleanField(default=True)),
                ("foreground_interval_seconds", models.PositiveIntegerField(default=60)),
                ("background_interval_seconds", models.PositiveIntegerField(default=180)),
                ("stale_after_seconds", models.PositiveIntegerField(default=420)),
                ("min_accuracy_meters", models.PositiveIntegerField(default=100)),
                ("accuracy_mode", models.CharField(choices=[("warn_only", "Warn Only"), ("reject_ping", "Reject Ping")], default="warn_only", max_length=20)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="live_tracking_policies", to="core.company")),
            ],
            options={"ordering": ["company_id", "name", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="livetrackingpolicy",
            constraint=models.UniqueConstraint(fields=("company", "name"), name="unique_live_tracking_policy_name"),
        ),
        migrations.AddField(
            model_name="livetrackingsession",
            name="company",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name="live_tracking_sessions", to="core.company"),
        ),
        migrations.AddField(
            model_name="livetrackingsession",
            name="policy",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="sessions", to="gsshop_hr.livetrackingpolicy"),
        ),
        migrations.AddField(
            model_name="livetrackingsession",
            name="attendance",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="live_tracking_sessions", to="core.attendance"),
        ),
        migrations.AddField(
            model_name="livetrackingsession",
            name="attendance_raw",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="live_tracking_sessions", to="gsshop_hr.rawattendance"),
        ),
        migrations.AddField(model_name="livetrackingsession", name="start_trigger", field=models.CharField(default="manual", max_length=20)),
        migrations.AddField(model_name="livetrackingsession", name="stop_reason", field=models.CharField(blank=True, max_length=30)),
        migrations.AddField(model_name="livetrackingsession", name="purpose", field=models.TextField(blank=True)),
        migrations.AddField(model_name="livetrackingsession", name="mobile_session_ref", field=models.CharField(blank=True, max_length=120)),
        migrations.AddField(model_name="livetrackingsession", name="device_uuid", field=models.CharField(blank=True, max_length=120)),
        migrations.AddField(model_name="livetrackingsession", name="start_latitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
        migrations.AddField(model_name="livetrackingsession", name="start_longitude", field=models.DecimalField(blank=True, decimal_places=7, max_digits=10, null=True)),
        migrations.AddField(model_name="livetrackingsession", name="last_accuracy_meters", field=models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True)),
        migrations.AddField(model_name="livetrackingsession", name="last_address", field=models.CharField(blank=True, max_length=255)),
        migrations.AddField(model_name="livetrackingsession", name="last_ping_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="livetrackingsession", name="location_count", field=models.PositiveIntegerField(default=0)),
        migrations.RunPython(backfill_live_tracking_company, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="livetrackingsession",
            name="company",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="live_tracking_sessions", to="core.company"),
        ),
        migrations.CreateModel(
            name="LiveTrackingLocation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("client_event_id", models.CharField(blank=True, max_length=120)),
                ("ping_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("received_at", models.DateTimeField(auto_now_add=False, default=django.utils.timezone.now, editable=False)),
                ("latitude", models.DecimalField(decimal_places=7, max_digits=10)),
                ("longitude", models.DecimalField(decimal_places=7, max_digits=10)),
                ("accuracy_meters", models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True)),
                ("altitude_meters", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
                ("speed_mps", models.DecimalField(blank=True, decimal_places=3, max_digits=10, null=True)),
                ("heading_degrees", models.DecimalField(blank=True, decimal_places=2, max_digits=7, null=True)),
                ("battery_level", models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True)),
                ("is_mock_location", models.BooleanField(default=False)),
                ("is_low_accuracy", models.BooleanField(default=False)),
                ("app_state", models.CharField(default="foreground", max_length=20)),
                ("source", models.CharField(default="mobile_gps", max_length=20)),
                ("address", models.CharField(blank=True, max_length=255)),
                ("raw_payload", models.JSONField(blank=True, default=dict)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="live_tracking_locations", to="core.company")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="live_tracking_locations", to="core.employee")),
                ("policy", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="locations", to="gsshop_hr.livetrackingpolicy")),
                ("session", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="locations", to="gsshop_hr.livetrackingsession")),
            ],
            options={"ordering": ["ping_time", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="livetrackingsession",
            constraint=models.UniqueConstraint(condition=models.Q(status="running"), fields=("employee",), name="unique_running_live_tracking_employee"),
        ),
        migrations.AddConstraint(
            model_name="livetrackinglocation",
            constraint=models.UniqueConstraint(condition=~models.Q(client_event_id=""), fields=("session", "client_event_id"), name="unique_live_tracking_client_event"),
        ),
        migrations.AddIndex(
            model_name="livetrackinglocation",
            index=models.Index(fields=["employee", "ping_time"], name="hr_live_loc_employee_time_idx"),
        ),
        migrations.AddIndex(
            model_name="livetrackinglocation",
            index=models.Index(fields=["session", "ping_time"], name="hr_live_loc_session_time_idx"),
        ),
    ]
