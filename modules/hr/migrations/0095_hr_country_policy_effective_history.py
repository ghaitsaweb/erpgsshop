from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0094_hr_employee_finance_lifecycle"),
    ]

    operations = [
        migrations.AlterField(
            model_name="hrcountrypolicyprofile",
            name="company",
            field=models.ForeignKey(
                on_delete=models.deletion.PROTECT,
                related_name="hr_country_policies",
                to="core.company",
            ),
        ),
        migrations.AddConstraint(
            model_name="hrcountrypolicyprofile",
            constraint=models.UniqueConstraint(
                fields=("company", "effective_date"),
                name="unique_hr_country_policy_effective_date",
            ),
        ),
    ]
