from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("gsshop_inventory", "0014_inventorytransfer_approval_status")]

    operations = [
        migrations.CreateModel(
            name="InventoryCostLayerConsumption",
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
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("amount", models.DecimalField(decimal_places=6, default=0, max_digits=24)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_cost_layer_consumptions",
                        to="core.company",
                    ),
                ),
                (
                    "cost_layer",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="consumptions",
                        to="gsshop_inventory.inventorycostlayer",
                    ),
                ),
                (
                    "outbound_stock_move",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_cost_consumptions",
                        to="core.stockmove",
                    ),
                ),
            ],
            options={
                "ordering": ["outbound_stock_move_id", "cost_layer_id", "pk"],
                "indexes": [
                    models.Index(
                        fields=["company", "outbound_stock_move"],
                        name="inv_cost_consume_move_idx",
                    ),
                    models.Index(
                        fields=["company", "cost_layer"],
                        name="inv_cost_consume_layer_idx",
                    ),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("outbound_stock_move", "cost_layer"),
                        name="unique_inventory_cost_layer_consumption",
                    )
                ],
            },
        ),
    ]
