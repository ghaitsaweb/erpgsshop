import django.core.validators
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0003_competency_library")]

    operations = [
        migrations.CreateModel(
            name="PerformanceFeedbackRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reviewer_group", models.CharField(choices=[("manager", "Manager"), ("subordinate", "Subordinate"), ("peer", "Peer")], default="peer", max_length=16)),
                ("status", models.CharField(choices=[("requested", "Requested"), ("in_progress", "In Progress"), ("submitted", "Submitted"), ("declined", "Declined")], default="requested", max_length=16)),
                ("score", models.DecimalField(blank=True, decimal_places=2, max_digits=4, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(5)])),
                ("response", models.TextField(blank=True)),
                ("requested_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("submitted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("review", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="feedback_requests", to="gs_hr_talent_management.performancereview")),
                ("reviewer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="performance_feedback_requests", to="core.employee")),
            ],
            options={"ordering": ["-created_at", "reviewer__name"]},
        ),
        migrations.AddConstraint(
            model_name="performancefeedbackrequest",
            constraint=models.UniqueConstraint(fields=("review", "reviewer"), name="unique_performance_feedback_reviewer"),
        ),
    ]
