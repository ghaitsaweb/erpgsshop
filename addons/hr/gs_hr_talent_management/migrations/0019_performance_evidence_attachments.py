import addons.hr.gs_hr_talent_management.models
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0018_goal_hierarchy")]

    operations = [
        migrations.AddField(
            model_name="performancegoal",
            name="performance_attachment",
            field=models.FileField(
                blank=True,
                help_text="Evidence supporting the goal result (max 10 MB).",
                null=True,
                upload_to="hr/talent/performance-evidence/",
                validators=[addons.hr.gs_hr_talent_management.models.validate_performance_attachment],
            ),
        ),
        migrations.AddField(
            model_name="performancereviewcompetency",
            name="performance_attachment",
            field=models.FileField(
                blank=True,
                help_text="Evidence supporting the competency rating (max 10 MB).",
                null=True,
                upload_to="hr/talent/performance-evidence/",
                validators=[addons.hr.gs_hr_talent_management.models.validate_performance_attachment],
            ),
        ),
    ]
