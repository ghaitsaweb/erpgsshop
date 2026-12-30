import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0020_employee_categories"),
        ("gsshop_inventory", "0011_inventoryputawayrule_inventoryrouterule"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryValuationSnapshot",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("valuation_date", models.DateField(db_index=True)),
                ("quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("unit_cost", models.DecimalField(decimal_places=6, default=0, max_digits=18)),
                ("total_value", models.DecimalField(decimal_places=6, default=0, max_digits=24)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_valuation_snapshots",
                        to="core.company",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_valuation_snapshots",
                        to="core.product",
                    ),
                ),
                (
                    "warehouse",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_valuation_snapshots",
                        to="core.warehouse",
                    ),
                ),
            ],
            options={
                "ordering": ["-valuation_date", "warehouse__name", "product__name", "pk"],
                "indexes": [
                    models.Index(
                        fields=["company", "valuation_date", "warehouse"],
                        name="inv_valuation_scope_idx",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("company", "warehouse", "product", "valuation_date"),
                        name="unique_inventory_valuation_snapshot",
                    )
                ],
            },
        ),
    ]
