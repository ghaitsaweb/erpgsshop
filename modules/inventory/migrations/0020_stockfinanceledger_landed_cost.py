from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0019_stockcount_accounting_lifecycle"),
    ]

    operations = [
        migrations.AlterField(
            model_name="inventorystockfinanceledger",
            name="kind",
            field=models.CharField(
                choices=[
                    ("in", "Receipt"),
                    ("out", "Issue"),
                    ("neg_out", "Negative Stock Issue"),
                    ("neg_settle", "Negative Stock Settlement"),
                    ("cogs_reval", "COGS Revaluation"),
                    ("count_reval", "Stock Count Revaluation"),
                    ("landed_cost", "Landed Cost"),
                ],
                max_length=20,
            ),
        ),
    ]
