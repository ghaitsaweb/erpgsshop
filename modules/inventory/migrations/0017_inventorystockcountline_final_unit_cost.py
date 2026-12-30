from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0016_stock_count_accounting_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorystockcountline",
            name="final_unit_cost",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                max_digits=18,
                null=True,
            ),
        ),
    ]
