import django.db.models.deletion
from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_finance", "0012_productaccountingrule_inventory_account"),
        ("gsshop_inventory", "0017_inventorystockcountline_final_unit_cost"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryStockFinanceLedger",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("source_key", models.CharField(max_length=180, unique=True)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("in", "Receipt"),
                            ("out", "Issue"),
                            ("neg_out", "Negative Stock Issue"),
                            ("neg_settle", "Negative Stock Settlement"),
                            ("cogs_reval", "COGS Revaluation"),
                            ("count_reval", "Stock Count Revaluation"),
                        ],
                        max_length=20,
                    ),
                ),
                ("reference", models.CharField(blank=True, max_length=120)),
                ("entry_date", models.DateField(db_index=True, default=django.utils.timezone.localdate)),
                ("quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("unit_cost", models.DecimalField(decimal_places=8, default=0, max_digits=18)),
                ("value", models.DecimalField(decimal_places=6, default=0, max_digits=24)),
                ("provisional_value", models.DecimalField(decimal_places=6, default=0, max_digits=24)),
                ("payload", models.JSONField(blank=True, default=dict)),
                (
                    "account",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_stock_finance_ledger_rows",
                        to="gsshop_finance.account",
                    ),
                ),
                (
                    "accounting_event",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_stock_finance_ledger_rows",
                        to="gsshop_finance.accountingintegrationevent",
                    ),
                ),
                (
                    "cause",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="settlement_rows",
                        to="gsshop_inventory.inventorystockfinanceledger",
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_stock_finance_ledger",
                        to="core.company",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_stock_finance_ledger",
                        to="core.product",
                    ),
                ),
                (
                    "stock_move",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_stock_finance_ledger",
                        to="core.stockmove",
                    ),
                ),
                (
                    "warehouse",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_stock_finance_ledger",
                        to="core.warehouse",
                    ),
                ),
            ],
            options={
                "ordering": ["entry_date", "pk"],
                "indexes": [
                    models.Index(
                        fields=["company", "product", "warehouse", "entry_date", "id"],
                        name="inv_sfl_scope_date_idx",
                    ),
                    models.Index(
                        fields=["company", "kind", "product", "warehouse"],
                        name="inv_sfl_kind_scope_idx",
                    ),
                ],
            },
        ),
    ]
