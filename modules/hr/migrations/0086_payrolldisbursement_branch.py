import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0085_job_position_public_portal"),
        ("organization", "0002_recordorganizationscope"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrolldisbursement",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="payroll_disbursements",
                to="organization.branch",
            ),
        ),
    ]
