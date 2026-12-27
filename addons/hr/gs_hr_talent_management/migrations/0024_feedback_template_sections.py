import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0023_calibration_approval")]

    operations = [
        migrations.CreateModel(
            name="FeedbackTemplateSection",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("code", models.CharField(max_length=100)),
                ("name", models.CharField(max_length=255)),
                ("weight", models.DecimalField(decimal_places=2, default=0, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("active", models.BooleanField(default=True)),
                ("template", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="sections", to="gs_hr_talent_management.feedbacktemplate")),
            ],
            options={"ordering": ["template_id", "sequence", "pk"]},
        ),
        migrations.AddField(
            model_name="feedbacktemplateline",
            name="section",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="lines", to="gs_hr_talent_management.feedbacktemplatesection"),
        ),
        migrations.AddConstraint(
            model_name="feedbacktemplatesection",
            constraint=models.UniqueConstraint(fields=("template", "code"), name="unique_feedback_template_section_code"),
        ),
    ]
