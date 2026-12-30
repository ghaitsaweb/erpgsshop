import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0009_inventorytransferline_destination_location_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventoryreplenishmentsnapshot",
            name="inventory_transfer",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="replenishment_source_snapshots",
                to="gsshop_inventory.inventorytransfer",
            ),
        ),
    ]
