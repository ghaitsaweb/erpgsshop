from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0021_product_barcode")]

    operations = [
        migrations.AddField(
            model_name="product",
            name="tracking_type",
            field=models.CharField(
                choices=[
                    ("none", "No Lot / Serial Tracking"),
                    ("lot", "Lot Tracking"),
                    ("serial", "Serial Tracking"),
                ],
                default="none",
                max_length=16,
            ),
        ),
    ]
