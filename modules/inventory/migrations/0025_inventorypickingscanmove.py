import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("gsshop_inventory", "0024_inventoryproductbarcode"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryPickingScanMove",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("uom", models.CharField(max_length=24)),
                (
                    "status",
                    models.CharField(
                        choices=[("open", "Open"), ("posted", "Posted"), ("cancelled", "Cancelled")],
                        db_index=True,
                        default="open",
                        max_length=16,
                    ),
                ),
                (
                    "batch",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scan_moves",
                        to="gsshop_inventory.inventorypickingbatch",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_picking_scan_moves",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "lot",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_picking_scan_moves",
                        to="gsshop_inventory.inventorylotserial",
                    ),
                ),
                (
                    "picking",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scan_moves",
                        to="gsshop_inventory.inventorypicking",
                    ),
                ),
                (
                    "picking_line",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scan_moves",
                        to="gsshop_inventory.inventorypickingline",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_picking_scan_moves",
                        to="core.product",
                    ),
                ),
                (
                    "stock_move",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="inventory_picking_scan_moves",
                        to="core.stockmove",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-pk"],
                "indexes": [
                    models.Index(
                        fields=["picking_line", "status", "lot"],
                        name="inv_pick_scan_move_line_idx",
                    ),
                    models.Index(
                        fields=["batch", "status", "created_at"],
                        name="inv_pick_scan_move_batch_idx",
                    ),
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(quantity__gt=0),
                        name="inventory_picking_scan_move_positive",
                    ),
                ],
            },
        ),
        migrations.AddField(
            model_name="inventorypickingscanevent",
            name="scan_move",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="scan_events",
                to="gsshop_inventory.inventorypickingscanmove",
            ),
        ),
    ]
