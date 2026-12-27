import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0026_individual_development_plans"),
        ("gsshop_hr", "0085_job_position_public_portal"),
    ]

    operations = [
        migrations.CreateModel(
            name="TalentCareerTransition",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(blank=True, default="", max_length=50)),
                ("name", models.CharField(max_length=255)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("in_review", "In Review"), ("approved", "Approved"), ("active", "Active"), ("closed", "Closed"), ("cancelled", "Cancelled")], default="draft", max_length=16)),
                ("priority", models.CharField(choices=[("low", "Low"), ("medium", "Medium"), ("high", "High"), ("critical", "Critical")], default="medium", max_length=16)),
                ("current_role", models.CharField(blank=True, default="", max_length=160)),
                ("target_role", models.CharField(blank=True, default="", max_length=160)),
                ("source_performance_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("source_competency_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("potential_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("readiness_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("last_rating", models.CharField(blank=True, default="", max_length=80)),
                ("suggested_action", models.CharField(choices=[("promotion", "Promotion"), ("mutation", "Mutation"), ("lateral_move", "Lateral Move"), ("rotation", "Rotation"), ("demotion", "Demotion"), ("retention", "Retention Action"), ("development_first", "Development First"), ("no_move", "No Move")], default="development_first", max_length=24)),
                ("decision_action", models.CharField(choices=[("promotion", "Promotion"), ("mutation", "Mutation"), ("lateral_move", "Lateral Move"), ("rotation", "Rotation"), ("demotion", "Demotion"), ("retention", "Retention Action"), ("development_first", "Development First"), ("no_move", "No Move")], default="development_first", max_length=24)),
                ("movement_fit", models.CharField(choices=[("strong_fit", "Strong Fit"), ("fit_with_development", "Fit with Development"), ("stretch_move", "Stretch Move"), ("not_recommended", "Not Recommended")], default="fit_with_development", max_length=24)),
                ("transition_risk", models.CharField(choices=[("low", "Low"), ("medium", "Medium"), ("high", "High")], default="medium", max_length=16)),
                ("target_effective_date", models.DateField(blank=True, null=True)),
                ("review_date", models.DateField(blank=True, null=True)),
                ("evaluation_preview", models.TextField(blank=True)),
                ("suggestion_rationale", models.TextField(blank=True)),
                ("support_plan", models.TextField(blank=True)),
                ("decision_note", models.TextField(blank=True)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_career_transitions", to="core.company")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_career_transitions", to="core.employee")),
                ("source_cycle", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_career_transitions", to="gs_hr_talent_management.performancecycle")),
                ("source_review", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_career_transitions", to="gs_hr_talent_management.performancereview")),
                ("current_department", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="current_talent_transitions", to="gsshop_hr.department")),
                ("target_department", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="target_talent_transitions", to="gsshop_hr.department")),
                ("target_job_position", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_transitions", to="gsshop_hr.jobposition")),
                ("linked_core_transition_request", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_transition_worksheets", to="gsshop_hr.careertransitionrequest")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="talentcareertransition",
            constraint=models.UniqueConstraint(condition=~models.Q(code=""), fields=("company", "code"), name="unique_talent_career_transition_code"),
        ),
    ]
