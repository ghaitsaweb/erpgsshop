from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0029_inventoryproofofdelivery_carrier"),
    ]

    operations = [
        migrations.AlterField(
            model_name="inventorypickingbatch",
            name="batch_type",
            field=models.CharField(
                choices=[
                    ("picking", "Batch Picking"),
                    ("packing", "Batch Packing"),
                    ("delivery", "Batch Delivery"),
                ],
                db_index=True,
                default="picking",
                max_length=12,
            ),
        ),
    ]

