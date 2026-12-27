import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0016_calibration_adjustments"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PerformanceReviewSnapshot",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("score", models.DecimalField(decimal_places=2, default=0, max_digits=4)),
                ("feedback_score", models.DecimalField(blank=True, decimal_places=2, max_digits=4, null=True)),
                ("feedback_response_count", models.PositiveIntegerField(default=0)),
                ("competency_score", models.DecimalField(blank=True, decimal_places=2, max_digits=4, null=True)),
                ("strengths", models.TextField(blank=True)),
                ("development_plan", models.TextField(blank=True)),
                ("payload", models.JSONField(blank=True, default=dict)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("published", "Published")], default="draft", max_length=16)),
                ("published_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("published_by", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="published_performance_review_snapshots", to=settings.AUTH_USER_MODEL)),
                ("review", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="publication_snapshot", to="gs_hr_talent_management.performancereview")),
            ],
            options={"ordering": ["-published_at", "-pk"]},
        ),
    ]
