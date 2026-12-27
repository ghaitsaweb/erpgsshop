import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0004_feedback_requests")]

    operations = [
        migrations.CreateModel(
            name="CalibrationFramework",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=100)),
                ("name", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True)),
                ("dimension", models.CharField(choices=[("4box", "4 Box"), ("9box", "9 Box"), ("12box", "12 Box")], default="9box", max_length=8)),
                ("x_axis_source", models.CharField(choices=[("performance", "Performance"), ("competency", "Competency")], default="performance", max_length=16)),
                ("y_axis_source", models.CharField(choices=[("performance", "Performance"), ("competency", "Competency")], default="competency", max_length=16)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("active", "Active")], default="draft", max_length=16)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="calibration_frameworks", to="core.company")),
            ],
            options={"ordering": ["name", "code"]},
        ),
        migrations.CreateModel(
            name="CalibrationResult",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("x_score", models.DecimalField(decimal_places=2, max_digits=4, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(5)])),
                ("y_score", models.DecimalField(decimal_places=2, max_digits=4, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(5)])),
                ("box_index", models.PositiveSmallIntegerField(default=1, editable=False)),
                ("box_label", models.CharField(blank=True, editable=False, max_length=80)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("finalized", "Finalized")], default="draft", max_length=16)),
                ("note", models.TextField(blank=True)),
                ("finalized_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("framework", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="results", to="gs_hr_talent_management.calibrationframework")),
                ("review", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="calibration_results", to="gs_hr_talent_management.performancereview")),
            ],
            options={"ordering": ["framework_id", "review__employee__name", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="calibrationframework",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_calibration_framework_code"),
        ),
        migrations.AddConstraint(
            model_name="calibrationresult",
            constraint=models.UniqueConstraint(fields=("framework", "review"), name="unique_calibration_result_review"),
        ),
    ]
