import django.db.models.deletion
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0015_calibration_box_classes"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CalibrationAdjustment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("requested_x_score", models.DecimalField(decimal_places=2, max_digits=4, validators=[MinValueValidator(0), MaxValueValidator(5)])),
                ("requested_y_score", models.DecimalField(decimal_places=2, max_digits=4, validators=[MinValueValidator(0), MaxValueValidator(5)])),
                ("reason", models.TextField()),
                ("previous_x_score", models.DecimalField(blank=True, decimal_places=2, editable=False, max_digits=4, null=True)),
                ("previous_y_score", models.DecimalField(blank=True, decimal_places=2, editable=False, max_digits=4, null=True)),
                ("previous_box_label", models.CharField(blank=True, editable=False, max_length=80)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("applied", "Applied")], default="draft", max_length=16)),
                ("adjusted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("adjusted_by", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="calibration_adjustments", to=settings.AUTH_USER_MODEL)),
                ("result", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="adjustments", to="gs_hr_talent_management.calibrationresult")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
    ]
