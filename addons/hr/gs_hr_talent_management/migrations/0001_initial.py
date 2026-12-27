import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("core", "0020_employee_categories"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PerformanceCycle",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=50)),
                ("name", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True)),
                ("planned_start_date", models.DateField()),
                ("planned_end_date", models.DateField()),
                ("status", models.CharField(choices=[("draft", "Draft"), ("manager_review", "Manager Review"), ("published_partially", "Published Partially"), ("active", "Active"), ("closed", "Closed")], default="draft", max_length=24)),
                ("closed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="performance_cycles", to="core.company")),
                ("owner", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="owned_performance_cycles", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-planned_start_date", "-pk"]},
        ),
        migrations.CreateModel(
            name="PerformanceCycleParticipant",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("cycle", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="participants", to="gs_hr_talent_management.performancecycle")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="performance_cycle_participations", to="core.employee")),
                ("manager", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="managed_performance_participants", to="core.employee")),
            ],
            options={"ordering": ["sequence", "employee__name", "pk"]},
        ),
        migrations.CreateModel(
            name="PerformanceGoal",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("objective", models.CharField(max_length=500)),
                ("description", models.TextField(blank=True)),
                ("goal_type", models.CharField(choices=[("percentage", "Percentage"), ("milestone", "Milestone")], default="percentage", max_length=20)),
                ("target", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("progress", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("metric", models.CharField(default="%", max_length=50)),
                ("weight", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("target_date", models.DateField(blank=True, null=True)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("active", "Active"), ("completed", "Completed")], default="draft", max_length=16)),
                ("manager_note", models.TextField(blank=True)),
                ("employee_note", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="performance_goals", to="core.company")),
                ("cycle", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="goals", to="gs_hr_talent_management.performancecycle")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="performance_goals", to="core.employee")),
            ],
            options={"ordering": ["cycle_id", "employee__name", "-weight", "pk"]},
        ),
        migrations.CreateModel(
            name="PerformanceReview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("in_review", "In Review"), ("completed", "Completed")], default="draft", max_length=16)),
                ("score", models.DecimalField(decimal_places=2, default=0, max_digits=4, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(5)])),
                ("strengths", models.TextField(blank=True)),
                ("development_plan", models.TextField(blank=True)),
                ("completed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="performance_reviews", to="core.company")),
                ("cycle", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reviews", to="gs_hr_talent_management.performancecycle")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="performance_reviews", to="core.employee")),
                ("reviewer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reviews_given", to="core.employee")),
            ],
            options={"ordering": ["-created_at", "employee__name"]},
        ),
        migrations.AddConstraint(
            model_name="performancecycle",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_performance_cycle_code"),
        ),
        migrations.AddConstraint(
            model_name="performancecycleparticipant",
            constraint=models.UniqueConstraint(fields=("cycle", "employee"), name="unique_performance_cycle_employee"),
        ),
        migrations.AddConstraint(
            model_name="performancegoal",
            constraint=models.UniqueConstraint(fields=("cycle", "employee", "objective"), name="unique_performance_goal_objective"),
        ),
        migrations.AddConstraint(
            model_name="performancereview",
            constraint=models.UniqueConstraint(fields=("cycle", "employee", "reviewer"), name="unique_performance_review_reviewer"),
        ),
    ]
