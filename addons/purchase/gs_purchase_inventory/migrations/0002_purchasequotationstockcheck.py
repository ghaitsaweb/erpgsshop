from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("core", "0019_company_logo"),
        ("gsshop_purchase", "0059_tender_timeline_parity"),
        ("gs_purchase_inventory", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="PurchaseQuotationStockCheck",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("checked_at", models.DateTimeField()),
                ("error_message", models.TextField(blank=True)),
                ("checked_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="purchase_quotation_stock_checks", to=settings.AUTH_USER_MODEL)),
                ("quotation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="purchase_inventory_stock_checks", to="gsshop_purchase.purchasequotation")),
            ],
            options={
                "ordering": ["-checked_at", "-pk"],
                "indexes": [models.Index(fields=["quotation", "-checked_at"], name="gs_rfq_stock_check_recent")],
            },
        ),
        migrations.CreateModel(
            name="PurchaseQuotationStockCheckLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("requested_qty", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("on_hand", models.DecimalField(blank=True, decimal_places=3, max_digits=18, null=True)),
                ("reserved", models.DecimalField(blank=True, decimal_places=3, max_digits=18, null=True)),
                ("available", models.DecimalField(blank=True, decimal_places=3, max_digits=18, null=True)),
                ("incoming", models.DecimalField(blank=True, decimal_places=3, max_digits=18, null=True)),
                ("shortage", models.DecimalField(blank=True, decimal_places=3, max_digits=18, null=True)),
                ("recommended_qty", models.DecimalField(blank=True, decimal_places=3, max_digits=18, null=True)),
                ("availability_status", models.CharField(choices=[("pending", "Pending Stock Check"), ("not_applicable", "Not Applicable"), ("no_stock_data", "No Stock Data"), ("partially_available", "Partially Available"), ("fully_available", "Fully Available"), ("error", "Stock Check Failed")], default="pending", max_length=32)),
                ("error_message", models.TextField(blank=True)),
                ("overpurchase_warning", models.BooleanField(default=False)),
                ("product", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="core.product")),
                ("quotation_line", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="gsshop_purchase.purchasequotationline")),
                ("stock_check", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="lines", to="gs_purchase_inventory.purchasequotationstockcheck")),
                ("warehouse", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="core.warehouse")),
            ],
            options={"ordering": ["pk"]},
        ),
    ]
