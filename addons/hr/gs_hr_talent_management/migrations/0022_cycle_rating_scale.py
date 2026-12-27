import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_hr_talent_management", "0021_kpi_computation_modes")]

    operations = [
        migrations.AddField(
            model_name="performancecycle",
            name="rating_scale",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="performance_cycles",
                to="gs_hr_talent_management.performanceratingscale",
            ),
        ),
    ]
