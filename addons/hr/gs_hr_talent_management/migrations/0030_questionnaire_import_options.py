from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0029_succession_plans"),
    ]

    operations = [
        migrations.AddField(
            model_name="feedbackquestion",
            name="option_labels",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
