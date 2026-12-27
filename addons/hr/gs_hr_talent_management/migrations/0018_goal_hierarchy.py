import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0017_review_publication_snapshots")]

    operations = [
        migrations.AddField(
            model_name="performancegoal",
            name="parent_goal",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="child_goals", to="gs_hr_talent_management.performancegoal"),
        ),
    ]
