from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0006_inventorypackagetype_inventorypackage_and_more"),
        ("gsshop_purchase", "0063_purchase_multitax_global_discount"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventoryreplenishmentsnapshot",
            name="purchase_request",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="inventory_replenishment_snapshots",
                to="gsshop_purchase.purchaserequest",
            ),
        ),
    ]
