import django.db.models.deletion
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0011_feedback_questions_answers")]

    operations = [
        migrations.CreateModel(
            name="FeedbackTemplate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=100)),
                ("name", models.CharField(max_length=255)),
                ("purpose", models.CharField(choices=[("feedback_360", "360 Feedback"), ("manager_review", "Manager Review"), ("competency_assessment", "Competency Assessment")], default="feedback_360", max_length=24)),
                ("description", models.TextField(blank=True)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("active", "Active")], default="draft", max_length=16)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="feedback_templates", to="core.company")),
            ],
            options={"ordering": ["name", "code"]},
        ),
        migrations.CreateModel(
            name="FeedbackTemplateLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("weight", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[MinValueValidator(0), MaxValueValidator(100)])),
                ("required", models.BooleanField(default=True)),
                ("active", models.BooleanField(default=True)),
                ("question", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="template_lines", to="gs_hr_talent_management.feedbackquestion")),
                ("template", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gs_hr_talent_management.feedbacktemplate")),
            ],
            options={"ordering": ["template_id", "sequence", "pk"]},
        ),
        migrations.AddField(
            model_name="performancecycle",
            name="feedback_template",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="performance_cycles", to="gs_hr_talent_management.feedbacktemplate"),
        ),
        migrations.AddConstraint(
            model_name="feedbacktemplate",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_feedback_template_code"),
        ),
        migrations.AddConstraint(
            model_name="feedbacktemplateline",
            constraint=models.UniqueConstraint(fields=("template", "question"), name="unique_feedback_template_question"),
        ),
    ]
