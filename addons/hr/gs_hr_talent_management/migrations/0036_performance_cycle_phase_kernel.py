from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0035_performance_review_kpis"),
    ]

    operations = [
        migrations.CreateModel(
            name="PerformanceCyclePhase",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=255)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("phase_type", models.CharField(choices=[("planning", "Planning"), ("self_review", "Self Review"), ("manager_review", "Manager Review"), ("calibration", "Calibration"), ("publication", "Publication")], default="manager_review", max_length=20)),
                ("reviewer_group", models.CharField(choices=[("employee", "Employee"), ("manager", "Manager"), ("peer", "Peer"), ("hr", "HR"), ("mixed", "Mixed")], default="manager", max_length=16)),
                ("planned_start_date", models.DateField(blank=True, null=True)),
                ("planned_end_date", models.DateField(blank=True, null=True)),
                ("minimum_reviewers", models.PositiveIntegerField(default=1)),
                ("maximum_reviewers", models.PositiveIntegerField(default=1)),
                ("required", models.BooleanField(default=True)),
                ("active", models.BooleanField(default=True)),
                ("cycle", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="phases", to="gs_hr_talent_management.performancecycle")),
            ],
            options={"ordering": ["cycle_id", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="performancecyclephase",
            constraint=models.UniqueConstraint(fields=("cycle", "code"), name="unique_performance_cycle_phase_code"),
        ),
        migrations.AddConstraint(
            model_name="performancecyclephase",
            constraint=models.UniqueConstraint(fields=("cycle", "sequence"), name="unique_performance_cycle_phase_sequence"),
        ),
        migrations.CreateModel(
            name="PerformanceCyclePhaseReviewer",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("reviewer_group", models.CharField(choices=[("employee", "Employee"), ("manager", "Manager"), ("peer", "Peer"), ("hr", "HR"), ("mixed", "Mixed")], default="manager", max_length=16)),
                ("required", models.BooleanField(default=True)),
                ("active", models.BooleanField(default=True)),
                ("phase", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="reviewer_rules", to="gs_hr_talent_management.performancecyclephase")),
                ("reviewer", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name="performance_cycle_phase_reviews", to="core.employee")),
            ],
            options={"ordering": ["phase_id", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="performancecyclephasereviewer",
            constraint=models.UniqueConstraint(fields=("phase", "sequence"), name="unique_performance_cycle_phase_reviewer_sequence"),
        ),
        migrations.CreateModel(
            name="PerformanceReviewPhase",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("in_progress", "In Progress"), ("submitted", "Submitted"), ("approved", "Approved"), ("skipped", "Skipped")], default="pending", max_length=16)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("response", models.JSONField(blank=True, default=dict)),
                ("note", models.TextField(blank=True)),
                ("phase", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="review_phases", to="gs_hr_talent_management.performancecyclephase")),
                ("review", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="phases", to="gs_hr_talent_management.performancereview")),
                ("reviewer", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name="performance_review_phases", to="core.employee")),
            ],
            options={"ordering": ["review_id", "phase__sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="performancereviewphase",
            constraint=models.UniqueConstraint(fields=("review", "phase"), name="unique_performance_review_phase"),
        ),
    ]
