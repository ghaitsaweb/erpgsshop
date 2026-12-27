import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0025_feedback_reviewer_rules"),
    ]

    operations = [
        migrations.CreateModel(
            name="IndividualDevelopmentPlan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(blank=True, default="", max_length=50)),
                ("name", models.CharField(max_length=255)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("in_review", "In Review"), ("approved", "Approved"), ("active", "Active"), ("closed", "Closed"), ("cancelled", "Cancelled")], default="draft", max_length=16)),
                ("priority", models.CharField(choices=[("low", "Low"), ("medium", "Medium"), ("high", "High"), ("critical", "Critical")], default="medium", max_length=16)),
                ("development_reason", models.CharField(choices=[("performance_gap", "Performance Gap"), ("competency_gap", "Competency Gap"), ("promotion_readiness", "Promotion Readiness"), ("succession_readiness", "Succession Readiness"), ("retention", "Retention / Engagement"), ("career_growth", "Career Growth")], default="performance_gap", max_length=32)),
                ("performance_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("competency_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("gap_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("performance_rating", models.CharField(blank=True, default="", max_length=80)),
                ("start_date", models.DateField(blank=True, null=True)),
                ("target_completion_date", models.DateField(blank=True, null=True)),
                ("progress_percentage", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("development_objective", models.TextField(blank=True)),
                ("gap_summary", models.TextField(blank=True)),
                ("success_measure", models.TextField(blank=True)),
                ("review_notes", models.TextField(blank=True)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="individual_development_plans", to="core.company")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="individual_development_plans", to="core.employee")),
                ("manager", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="managed_development_plans", to="core.employee")),
                ("coach", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="coached_development_plans", to="core.employee")),
                ("source_cycle", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="individual_development_plans", to="gs_hr_talent_management.performancecycle")),
                ("source_review", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="individual_development_plans", to="gs_hr_talent_management.performancereview")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="IndividualDevelopmentPlanAction",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("action_type", models.CharField(choices=[("training", "Training"), ("coaching", "Coaching"), ("mentoring", "Mentoring"), ("project_assignment", "Project Assignment"), ("job_shadowing", "Job Shadowing"), ("certification", "Certification"), ("self_learning", "Self Learning")], default="training", max_length=24)),
                ("name", models.CharField(max_length=255)),
                ("competency_area", models.CharField(blank=True, default="", max_length=160)),
                ("due_date", models.DateField(blank=True, null=True)),
                ("status", models.CharField(choices=[("planned", "Planned"), ("in_progress", "In Progress"), ("completed", "Completed"), ("blocked", "Blocked"), ("cancelled", "Cancelled")], default="planned", max_length=16)),
                ("progress_percentage", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("expected_outcome", models.TextField(blank=True)),
                ("completion_note", models.TextField(blank=True)),
                ("owner", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="owned_development_actions", to="core.employee")),
                ("plan", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="actions", to="gs_hr_talent_management.individualdevelopmentplan")),
            ],
            options={"ordering": ["plan_id", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="individualdevelopmentplan",
            constraint=models.UniqueConstraint(condition=~models.Q(code=""), fields=("company", "code"), name="unique_individual_development_plan_code"),
        ),
    ]
