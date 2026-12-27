import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0027_talent_career_transitions"),
        ("gsshop_hr", "0085_job_position_public_portal"),
    ]

    operations = [
        migrations.CreateModel(
            name="TalentPool",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(blank=True, default="", max_length=50)),
                ("name", models.CharField(max_length=255)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("in_review", "In Review"), ("approved", "Approved"), ("active", "Active"), ("closed", "Closed"), ("cancelled", "Cancelled")], default="draft", max_length=16)),
                ("priority", models.CharField(choices=[("low", "Low"), ("medium", "Medium"), ("high", "High"), ("critical", "Critical")], default="medium", max_length=16)),
                ("pool_type", models.CharField(choices=[("high_potential", "High Potential"), ("future_leader", "Future Leader"), ("critical_role", "Critical Role Bench"), ("specialist", "Specialist / Expert"), ("emerging_talent", "Emerging Talent"), ("retention_risk", "Retention Risk"), ("diversity_pipeline", "Diversity Pipeline")], default="high_potential", max_length=32)),
                ("governance_method", models.CharField(choices=[("manager_nomination", "Manager Nomination"), ("performance_rule", "Performance Rule"), ("calibration_panel", "Calibration Panel"), ("assessment_center", "Assessment Center"), ("manual_curated", "Manual Curated")], default="calibration_panel", max_length=32)),
                ("minimum_performance_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("minimum_potential_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("minimum_readiness_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("pool_strength_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("review_frequency_months", models.PositiveSmallIntegerField(default=6)),
                ("next_review_date", models.DateField(blank=True, null=True)),
                ("entry_criteria", models.TextField(blank=True)),
                ("exit_criteria", models.TextField(blank=True)),
                ("calibration_note", models.TextField(blank=True)),
                ("development_strategy", models.TextField(blank=True)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_pools", to="core.company")),
                ("department", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_pools", to="gsshop_hr.department")),
                ("job_position", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_pools", to="gsshop_hr.jobposition")),
                ("owner", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="owned_talent_pools", to="auth.user")),
                ("source_cycle", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_pools", to="gs_hr_talent_management.performancecycle")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="TalentPoolMember",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("status", models.CharField(choices=[("nominated", "Nominated"), ("active", "Active"), ("development", "In Development"), ("ready", "Ready"), ("graduated", "Graduated"), ("removed", "Removed")], default="nominated", max_length=16)),
                ("segment", models.CharField(choices=[("star", "Star / HiPo"), ("solid_performer", "Solid Performer"), ("emerging", "Emerging"), ("specialist", "Specialist"), ("watchlist", "Watchlist"), ("retention_risk", "Retention Risk")], default="emerging", max_length=24)),
                ("nine_box_cell", models.CharField(choices=[("low_perf_low_potential", "Low Performance / Low Potential"), ("low_perf_med_potential", "Low Performance / Medium Potential"), ("low_perf_high_potential", "Low Performance / High Potential"), ("med_perf_low_potential", "Medium Performance / Low Potential"), ("med_perf_med_potential", "Medium Performance / Medium Potential"), ("med_perf_high_potential", "Medium Performance / High Potential"), ("high_perf_low_potential", "High Performance / Low Potential"), ("high_perf_med_potential", "High Performance / Medium Potential"), ("high_perf_high_potential", "High Performance / High Potential")], default="med_perf_med_potential", max_length=32)),
                ("performance_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("potential_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("readiness_score", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("retention_risk", models.CharField(choices=[("low", "Low"), ("medium", "Medium"), ("high", "High")], default="medium", max_length=16)),
                ("joined_date", models.DateField(blank=True, null=True)),
                ("next_review_date", models.DateField(blank=True, null=True)),
                ("entry_reason", models.TextField(blank=True)),
                ("development_note", models.TextField(blank=True)),
                ("pool", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="members", to="gs_hr_talent_management.talentpool")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="talent_pool_memberships", to="core.employee")),
                ("source_review", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_pool_memberships", to="gs_hr_talent_management.performancereview")),
                ("current_job_position", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_pool_memberships", to="gsshop_hr.jobposition")),
                ("current_department", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="talent_pool_memberships", to="gsshop_hr.department")),
            ],
            options={"ordering": ["pool_id", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="talentpool",
            constraint=models.UniqueConstraint(condition=~models.Q(code=""), fields=("company", "code"), name="unique_talent_pool_code"),
        ),
        migrations.AddConstraint(
            model_name="talentpoolmember",
            constraint=models.UniqueConstraint(fields=("pool", "employee"), name="unique_talent_pool_member_employee"),
        ),
    ]
