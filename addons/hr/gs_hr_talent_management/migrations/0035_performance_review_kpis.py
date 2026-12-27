import addons.hr.gs_hr_talent_management.models
from django.db import migrations, models
import django.core.validators
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0034_competency_template_job_assignment"),
    ]

    operations = [
        migrations.CreateModel(
            name="PerformanceReviewKPI",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("baseline_target", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("adjusted_target", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("lower_bound", models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                ("upper_bound", models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                ("performance_direction", models.CharField(choices=[("higher", "The Higher the Better"), ("lower", "The Lower the Better")], default="higher", max_length=8)),
                ("metric", models.CharField(default="%", max_length=50)),
                ("weight", models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ("current_value", models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                ("self_score", models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("manager_score", models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("status", models.CharField(choices=[("at_risk", "At Risk"), ("on_track", "On Track"), ("exceeding", "Exceeding")], default="at_risk", max_length=16)),
                ("note", models.TextField(blank=True)),
                ("performance_attachment", models.FileField(blank=True, help_text="Evidence supporting the KPI result (max 10 MB).", null=True, upload_to="hr/talent/performance-evidence/", validators=[addons.hr.gs_hr_talent_management.models.validate_performance_attachment])),
                ("kpi", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="review_ratings", to="gs_hr_talent_management.talentkpi")),
                ("review", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="kpi_ratings", to="gs_hr_talent_management.performancereview")),
                ("target_level", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="review_ratings", to="gs_hr_talent_management.talentkpiscoringclass")),
                ("template_line", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="review_ratings", to="gs_hr_talent_management.talentkpitemplateline")),
            ],
            options={"ordering": ["review_id", "weight", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="performancereviewkpi",
            constraint=models.UniqueConstraint(fields=("review", "kpi"), name="unique_performance_review_kpi"),
        ),
        migrations.AddField(
            model_name="performancereviewsnapshot",
            name="kpi_score",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=4, null=True),
        ),
    ]
