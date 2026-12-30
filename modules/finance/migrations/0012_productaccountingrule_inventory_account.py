import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_finance", "0011_inventoryaccountingsettings_stock_count_accounts"),
    ]

    operations = [
        migrations.AddField(
            model_name="productaccountingrule",
            name="inventory_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="product_inventory_rules",
                to="gsshop_finance.account",
            ),
        ),
    ]
