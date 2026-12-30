from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("core", "0019_company_logo"),
        ("gsshop_purchase", "0059_tender_timeline_parity"),
        ("gsshop_inventory", "0006_inventorypackagetype_inventorypackage_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="PurchaseInventorySetting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("is_pr_stock_check_required", models.BooleanField(default=True)),
                ("is_pr_stock_reason_required", models.BooleanField(default=True)),
                ("pr_stock_check_failure_policy", models.CharField(choices=[("block", "Block Approval"), ("exception", "Allow With Exception")], default="block", max_length=16)),
                ("pr_overstock_threshold", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("is_po_stock_check_required", models.BooleanField(default=True)),
                ("company", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="purchase_inventory_setting", to="core.company")),
            ],
        ),
        migrations.CreateModel(
            name="PurchaseOrderStockCheck",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("checked_at", models.DateTimeField()),
                ("error_message", models.TextField(blank=True)),
                ("checked_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="purchase_order_stock_checks", to=settings.AUTH_USER_MODEL)),
                ("order", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="purchase_inventory_stock_checks", to="core.purchaseorder")),
            ],
            options={
                "ordering": ["-checked_at", "-pk"],
                "indexes": [models.Index(fields=["order", "-checked_at"], name="gs_po_stock_check_recent")],
            },
        ),
        migrations.CreateModel(
            name="PurchaseRequestStockCheck",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("status", models.CharField(choices=[("pending", "Pending Stock Check"), ("proceed", "Proceed"), ("review_required", "Review Required"), ("potential_overstock", "Potential Overstock"), ("failed", "Stock Check Failed")], default="pending", max_length=32)),
                ("checked_at", models.DateTimeField()),
                ("error_message", models.TextField(blank=True)),
                ("is_final", models.BooleanField(default=False)),
                ("checked_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="purchase_request_stock_checks", to=settings.AUTH_USER_MODEL)),
                ("request", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="purchase_inventory_stock_checks", to="gsshop_purchase.purchaserequest")),
            ],
            options={
                "ordering": ["-checked_at", "-pk"],
                "indexes": [models.Index(fields=["request", "-checked_at"], name="gs_pr_stock_check_recent")],
            },
        ),
        migrations.CreateModel(
            name="PurchaseOrderStockCheckLine",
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
                ("stock_check", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="lines", to="gs_purchase_inventory.purchaseorderstockcheck")),
                ("order_line", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="core.purchaseorderline")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="core.product")),
                ("warehouse", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="core.warehouse")),
            ],
            options={"ordering": ["pk"]},
        ),
        migrations.CreateModel(
            name="PurchaseRequestStockCheckLine",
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
                ("potential_excess", models.DecimalField(blank=True, decimal_places=3, max_digits=18, null=True)),
                ("recommendation", models.CharField(choices=[("pending", "Pending Stock Check"), ("proceed", "Proceed"), ("review_required", "Review Required"), ("potential_overstock", "Potential Overstock"), ("failed", "Stock Check Failed")], default="pending", max_length=32)),
                ("error_message", models.TextField(blank=True)),
                ("stock_check", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="lines", to="gs_purchase_inventory.purchaserequeststockcheck")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="core.product")),
                ("request_line", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="gsshop_purchase.purchaserequestline")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="core.warehouse")),
            ],
            options={"ordering": ["pk"]},
        ),
    ]
