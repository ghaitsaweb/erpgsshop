import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0024_feedback_template_sections")]

    operations = [
        migrations.CreateModel(
            name="FeedbackTemplateReviewerRule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reviewer_group", models.CharField(choices=[("manager", "Manager"), ("subordinate", "Subordinate"), ("peer", "Peer")], max_length=16)),
                ("weight", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("minimum_reviewers", models.PositiveSmallIntegerField(default=0)),
                ("maximum_reviewers", models.PositiveSmallIntegerField(default=1)),
                ("required", models.BooleanField(default=False)),
                ("active", models.BooleanField(default=True)),
                ("template", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="reviewer_rules", to="gs_hr_talent_management.feedbacktemplate")),
            ],
            options={"ordering": ["template_id", "reviewer_group", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="feedbacktemplatereviewerrule",
            constraint=models.UniqueConstraint(fields=("template", "reviewer_group"), name="unique_feedback_template_reviewer_group"),
        ),
    ]
