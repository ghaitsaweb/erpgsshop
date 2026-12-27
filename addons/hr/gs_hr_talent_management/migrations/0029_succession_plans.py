import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0028_talent_pools"),
        ("gsshop_hr", "0085_job_position_public_portal"),
    ]

    operations = [
        migrations.CreateModel(
            name="SuccessionPlan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(blank=True, default="", max_length=50)),
                ("name", models.CharField(max_length=255)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("in_review", "In Review"), ("approved", "Approved"), ("active", "Active"), ("closed", "Closed"), ("cancelled", "Cancelled")], default="draft", max_length=16)),
                ("priority", models.CharField(choices=[("low", "Low"), ("medium", "Medium"), ("high", "High"), ("critical", "Critical")], default="high", max_length=16)),
                ("criticality", models.CharField(choices=[("standard", "Standard"), ("key_role", "Key Role"), ("critical_role", "Critical Role"), ("executive", "Executive / Strategic")], default="critical_role", max_length=24)),
                ("strategy", models.CharField(choices=[("internal_successor", "Internal Successor"), ("build_pipeline", "Build Talent Pipeline"), ("external_hiring", "External Hiring Backup"), ("interim_coverage", "Interim Coverage")], default="internal_successor", max_length=32)),
                ("vacancy_risk", models.CharField(choices=[("low", "Low"), ("medium", "Medium"), ("high", "High")], default="medium", max_length=16)),
                ("minimum_performance_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("minimum_potential_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("minimum_readiness_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("minimum_rating", models.CharField(blank=True, default="", max_length=80)),
                ("bench_strength_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("target_ready_date", models.DateField(blank=True, null=True)),
                ("review_date", models.DateField(blank=True, null=True)),
                ("qualification_note", models.TextField(blank=True)),
                ("performance_signal_note", models.TextField(blank=True)),
                ("business_impact_note", models.TextField(blank=True)),
                ("next_action", models.TextField(blank=True)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="succession_plans", to="core.company")),
                ("department", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="succession_plans", to="gsshop_hr.department")),
                ("target_job_position", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="succession_plans", to="gsshop_hr.jobposition")),
                ("incumbent", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="incumbent_succession_plans", to="core.employee")),
                ("owner", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="owned_succession_plans", to="auth.user")),
                ("source_cycle", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="succession_plans", to="gs_hr_talent_management.performancecycle")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="SuccessionCandidate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("candidate_role", models.CharField(choices=[("primary", "Primary Successor"), ("backup", "Backup Successor"), ("emergency", "Emergency Cover"), ("pipeline", "Pipeline Candidate")], default="pipeline", max_length=16)),
                ("nomination_status", models.CharField(choices=[("nominated", "Nominated"), ("calibrating", "Calibrating"), ("approved", "Approved"), ("rejected", "Rejected"), ("on_hold", "On Hold")], default="nominated", max_length=16)),
                ("readiness_level", models.CharField(choices=[("ready_now", "Ready Now"), ("one_to_two_years", "1-2 Years"), ("developing", "Need Development"), ("watchlist", "Watchlist")], default="developing", max_length=24)),
                ("performance_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("potential_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("readiness_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("retention_risk", models.CharField(choices=[("low", "Low"), ("medium", "Medium"), ("high", "High")], default="medium", max_length=16)),
                ("nomination_reason", models.TextField(blank=True)),
                ("development_gap", models.TextField(blank=True)),
                ("next_action", models.TextField(blank=True)),
                ("plan", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="candidates", to="gs_hr_talent_management.successionplan")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="succession_candidates", to="core.employee")),
                ("current_job_position", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="succession_candidates", to="gsshop_hr.jobposition")),
                ("current_department", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="succession_candidates", to="gsshop_hr.department")),
                ("source_review", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="succession_candidates", to="gs_hr_talent_management.performancereview")),
                ("nominated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="succession_nominations", to="auth.user")),
            ],
            options={"ordering": ["plan_id", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="successionplan",
            constraint=models.UniqueConstraint(condition=~models.Q(code=""), fields=("company", "code"), name="unique_succession_plan_code"),
        ),
        migrations.AddConstraint(
            model_name="successioncandidate",
            constraint=models.UniqueConstraint(fields=("plan", "employee"), name="unique_succession_plan_candidate"),
        ),
    ]
