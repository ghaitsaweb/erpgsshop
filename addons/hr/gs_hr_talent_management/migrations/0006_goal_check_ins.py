import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0005_calibration"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PerformanceGoalCheckIn",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("check_in_date", models.DateField()),
                ("start_value", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("updated_value", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("target_value", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("progress_percentage", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=6)),
                ("confidence_level", models.DecimalField(decimal_places=2, default=80, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("health", models.CharField(choices=[("on_track", "On Track"), ("at_risk", "At Risk"), ("off_track", "Off Track"), ("completed", "Completed")], default="on_track", editable=False, max_length=16)),
                ("progress_notes", models.TextField(blank=True)),
                ("blockers", models.TextField(blank=True)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("submitted", "Submitted")], default="draft", max_length=16)),
                ("submitted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("goal", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="check_ins", to="gs_hr_talent_management.performancegoal")),
                ("submitted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="submitted_performance_goal_check_ins", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-check_in_date", "-created_at", "-pk"]},
        ),
    ]
