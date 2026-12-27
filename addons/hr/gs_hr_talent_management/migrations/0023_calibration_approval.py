import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("gs_hr_talent_management", "0022_cycle_rating_scale"),
    ]

    operations = [
        migrations.AddField(
            model_name="calibrationframework",
            name="approval_required",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="CalibrationApproval",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("submitted", "Submitted"), ("approved", "Approved"), ("rejected", "Rejected")], default="draft", max_length=16)),
                ("submitted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("decided_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("decision_note", models.TextField(blank=True)),
                ("decided_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="decided_calibration_approvals", to=settings.AUTH_USER_MODEL)),
                ("requested_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="submitted_calibration_approvals", to=settings.AUTH_USER_MODEL)),
                ("result", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="approval", to="gs_hr_talent_management.calibrationresult")),
            ],
            options={"ordering": ["-submitted_at", "-pk"]},
        ),
    ]
