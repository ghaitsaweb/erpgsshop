import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0023_inventorypickingbatch"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryProductBarcode",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("barcode", models.CharField(db_index=True, max_length=255)),
                ("unit", models.CharField(blank=True, max_length=24)),
                ("quantity_factor", models.DecimalField(decimal_places=6, default=1, max_digits=18)),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_product_barcodes", to="core.company")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_product_barcodes", to="core.product")),
            ],
            options={
                "ordering": ["company_id", "barcode", "pk"],
                "indexes": [
                    models.Index(fields=["company", "barcode", "active"], name="inv_product_barcode_idx"),
                ],
            },
        ),
    ]
