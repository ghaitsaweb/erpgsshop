from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0020_team_goal_contribution")]

    operations = [
        migrations.AddField(
            model_name="talentkpi",
            name="computation_field",
            field=models.CharField(
                choices=[("target", "Goal Target"), ("progress", "Goal Progress")],
                default="progress",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="talentkpi",
            name="computation_mode",
            field=models.CharField(
                choices=[
                    ("manual", "Recorded Manually"),
                    ("count", "Automatic: Number of Goals"),
                    ("sum", "Automatic: Sum of Goal Values"),
                ],
                default="manual",
                max_length=16,
            ),
        ),
    ]
