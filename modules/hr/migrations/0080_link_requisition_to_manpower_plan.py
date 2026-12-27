import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0079_manpower_plan"),
    ]

    operations = [
        migrations.AddField(
            model_name="manpowerrequisition",
            name="plan",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="requisitions",
                to="gsshop_hr.manpowerplan",
            ),
        ),
        migrations.AddField(
            model_name="manpowerrequisition",
            name="plan_line",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="requisitions",
                to="gsshop_hr.manpowerplanline",
            ),
        ),
        migrations.AddConstraint(
            model_name="manpowerrequisition",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ["draft", "submitted", "approved"])),
                fields=("plan_line",),
                name="unique_active_manpower_plan_line",
            ),
        ),
    ]
