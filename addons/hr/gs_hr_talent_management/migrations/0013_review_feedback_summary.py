from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0012_feedback_templates")]

    operations = [
        migrations.AddField(
            model_name="performancereview",
            name="feedback_score",
            field=models.DecimalField(blank=True, decimal_places=2, editable=False, max_digits=4, null=True),
        ),
        migrations.AddField(
            model_name="performancereview",
            name="feedback_response_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
    ]
