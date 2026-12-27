from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_talent_management", "0030_questionnaire_import_options"),
    ]

    operations = [
        migrations.AddField(
            model_name="feedbacktemplateline",
            name="comment_allowed",
            field=models.BooleanField(default=True),
        ),
    ]
