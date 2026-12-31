from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0028_inventoryshipmentchain"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventoryproofofdelivery",
            name="carrier_name",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="inventoryproofofdelivery",
            name="tracking_reference",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="inventoryproofofdelivery",
            name="dispatched_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="inventoryproofofdelivery",
            name="delivered_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]

