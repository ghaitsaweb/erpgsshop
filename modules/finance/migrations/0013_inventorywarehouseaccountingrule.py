import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_initial"),
        ("gsshop_finance", "0012_productaccountingrule_inventory_account"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryWarehouseAccountingRule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("active", models.BooleanField(default=True)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_warehouse_accounting_rules",
                        to="core.company",
                    ),
                ),
                (
                    "cogs_account",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_warehouse_cogs_rules",
                        to="gsshop_finance.account",
                    ),
                ),
                (
                    "inventory_account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_warehouse_inventory_rules",
                        to="gsshop_finance.account",
                    ),
                ),
                (
                    "variance_account",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_warehouse_variance_rules",
                        to="gsshop_finance.account",
                    ),
                ),
                (
                    "warehouse",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_accounting_rule",
                        to="core.warehouse",
                    ),
                ),
            ],
            options={
                "verbose_name": "Inventory Warehouse Accounting Rule",
                "verbose_name_plural": "Inventory Warehouse Accounting Rules",
            },
        ),
    ]
