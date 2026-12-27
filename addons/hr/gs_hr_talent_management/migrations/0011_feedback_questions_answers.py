import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0010_review_competency_weight")]

    operations = [
        migrations.CreateModel(
            name="FeedbackQuestion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=100)),
                ("name", models.CharField(max_length=255)),
                ("prompt", models.TextField()),
                ("question_type", models.CharField(choices=[("likert", "Likert Scale"), ("descriptive", "Descriptive Feedback")], default="likert", max_length=16)),
                ("scale_points", models.PositiveSmallIntegerField(blank=True, default=5, null=True, validators=[django.core.validators.MinValueValidator(2), django.core.validators.MaxValueValidator(10)])),
                ("answer_direction", models.CharField(choices=[("higher", "Higher is Better"), ("lower", "Lower is Better")], default="higher", max_length=8)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="feedback_questions", to="core.company")),
            ],
            options={"ordering": ["name", "code"]},
        ),
        migrations.CreateModel(
            name="PerformanceFeedbackAnswer",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("score", models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(10)])),
                ("response", models.TextField(blank=True)),
                ("question", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="feedback_answers", to="gs_hr_talent_management.feedbackquestion")),
                ("request", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="answers", to="gs_hr_talent_management.performancefeedbackrequest")),
            ],
            options={"ordering": ["request_id", "question__name", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="feedbackquestion",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_feedback_question_code"),
        ),
        migrations.AddConstraint(
            model_name="performancefeedbackanswer",
            constraint=models.UniqueConstraint(fields=("request", "question"), name="unique_feedback_answer_question"),
        ),
    ]
