import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0020_stockfinanceledger_landed_cost"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryScannerProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("name", models.CharField(max_length=120)),
                ("input_mode", models.CharField(choices=[("hardware", "Hardware Scanner"), ("camera", "Camera Scanner"), ("both", "Hardware + Camera")], default="both", max_length=12)),
                ("default_quantity", models.DecimalField(decimal_places=3, default=1, max_digits=18)),
                ("auto_submit", models.BooleanField(default=False)),
                ("allow_lot_scan", models.BooleanField(default=True)),
                ("allow_manual_product", models.BooleanField(default=True)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_scanner_profiles", to="core.company")),
                ("warehouse", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_scanner_profiles", to="core.warehouse")),
            ],
            options={"ordering": ["warehouse_id", "name"]},
        ),
        migrations.AddConstraint(
            model_name="inventoryscannerprofile",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_inventory_scanner_profile_code"),
        ),
    ]
