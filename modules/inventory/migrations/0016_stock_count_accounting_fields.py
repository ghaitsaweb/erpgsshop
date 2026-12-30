import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_finance", "0011_inventoryaccountingsettings_stock_count_accounts"),
        ("gsshop_inventory", "0015_inventorycostlayerconsumption"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorystockcount",
            name="inv_gain_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_stock_count_gain_accounts",
                to="gsshop_finance.account",
            ),
        ),
        migrations.AddField(
            model_name="inventorystockcount",
            name="inv_loss_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_stock_count_loss_accounts",
                to="gsshop_finance.account",
            ),
        ),
        migrations.AddField(
            model_name="inventorystockcount",
            name="inv_revaluation_gain_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_stock_count_revaluation_gain_accounts",
                to="gsshop_finance.account",
            ),
        ),
        migrations.AddField(
            model_name="inventorystockcount",
            name="inv_revaluation_loss_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_stock_count_revaluation_loss_accounts",
                to="gsshop_finance.account",
            ),
        ),
        migrations.AddField(
            model_name="inventorystockcountline",
            name="unit_cost",
            field=models.DecimalField(decimal_places=6, default=0, max_digits=18),
        ),
    ]
