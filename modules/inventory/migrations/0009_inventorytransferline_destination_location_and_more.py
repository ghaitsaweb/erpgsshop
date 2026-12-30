import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0020_employee_categories"),
        ("gsshop_inventory", "0008_inventorytransfer_inventorytransferline_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorytransferline",
            name="destination_location",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="destination_inventory_transfer_lines",
                to="gsshop_inventory.inventorylocation",
            ),
        ),
        migrations.AddField(
            model_name="inventorytransferline",
            name="lot",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_transfer_lines",
                to="gsshop_inventory.inventorylotserial",
            ),
        ),
        migrations.AddField(
            model_name="inventorytransferline",
            name="source_location",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="source_inventory_transfer_lines",
                to="gsshop_inventory.inventorylocation",
            ),
        ),
        migrations.CreateModel(
            name="InventoryMovementDetail",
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
                (
                    "location",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_movement_details",
                        to="gsshop_inventory.inventorylocation",
                    ),
                ),
                (
                    "lot",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_movement_details",
                        to="gsshop_inventory.inventorylotserial",
                    ),
                ),
                (
                    "stock_move",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_movement_detail",
                        to="core.stockmove",
                    ),
                ),
            ],
            options={
                "ordering": ["stock_move_id"],
                "indexes": [
                    models.Index(
                        fields=["location", "lot"],
                        name="inv_move_detail_position_idx",
                    )
                ],
            },
        ),
    ]
