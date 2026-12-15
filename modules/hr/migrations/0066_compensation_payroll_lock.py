import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0065_seed_hmx_payslip_types"),
    ]

    operations = [
        migrations.AddField(
            model_name="compensationbenefit",
            name="payroll_locked_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="compensationbenefit",
            name="payroll_locked_by_run",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="locked_compensation_snapshots",
                to="gsshop_hr.payrollrun",
            ),
        ),
    ]
