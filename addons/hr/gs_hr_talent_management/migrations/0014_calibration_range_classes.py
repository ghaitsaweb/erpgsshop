import django.db.models.deletion
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0013_review_feedback_summary")]

    operations = [
        migrations.CreateModel(
            name="CalibrationRangeClass",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("axis", models.CharField(choices=[("x", "X Axis"), ("y", "Y Axis")], default="x", max_length=1)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("name", models.CharField(max_length=120)),
                ("min_score", models.DecimalField(decimal_places=2, default=0, max_digits=4)),
                ("max_score", models.DecimalField(decimal_places=2, default=5, max_digits=4)),
                ("framework", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="range_classes", to="gs_hr_talent_management.calibrationframework")),
            ],
            options={"ordering": ["framework_id", "axis", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="calibrationrangeclass",
            constraint=models.UniqueConstraint(fields=("framework", "axis", "sequence"), name="unique_calibration_range_sequence"),
        ),
    ]
