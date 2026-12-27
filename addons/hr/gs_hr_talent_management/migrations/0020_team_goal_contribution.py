from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0019_performance_evidence_attachments")]

    operations = [
        migrations.AddField(
            model_name="performancegoal",
            name="allow_manager_override",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="performancegoal",
            name="allocation_method",
            field=models.CharField(
                choices=[("equal_split", "Equal Split")],
                default="equal_split",
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="performancegoal",
            name="contribution_mode",
            field=models.CharField(
                choices=[
                    ("same_target_per_member", "Same Target per Member"),
                    ("cascaded_goal", "Cascaded Goal"),
                ],
                default="same_target_per_member",
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="performancegoal",
            name="goal_level",
            field=models.CharField(
                choices=[("company", "Company"), ("team", "Team"), ("individual", "Individual")],
                default="individual",
                max_length=16,
            ),
        ),
    ]
