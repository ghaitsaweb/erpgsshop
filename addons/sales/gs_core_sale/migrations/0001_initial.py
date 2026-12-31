import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("core", "0021_product_barcode"),
        ("organization", "0002_recordorganizationscope"),
        ("gsshop_inventory", "0020_stockfinanceledger_landed_cost"),
    ]

    operations = [
        migrations.CreateModel(
            name="DirectSale",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("confirmed", "Confirmed"), ("waiting_stock", "Waiting Stock"), ("invoice_posted", "Invoice Posted"), ("done", "Done"), ("payment_pending", "Payment Pending"), ("cancelled", "Cancelled"), ("failed", "Failed")], db_index=True, default="draft", max_length=24)),
                ("auto_done_do", models.BooleanField(default=True, help_text="Automatically reserve, validate, and complete the delivery when stock is available.")),
                ("confirmed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("completed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("failure_message", models.TextField(blank=True, editable=False)),
                ("branch", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="direct_sales", to="organization.branch")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="direct_sales", to="core.company")),
                ("invoice", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="direct_sale", to="core.invoice")),
                ("picking", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="direct_sale", to="gsshop_inventory.inventorypicking")),
                ("sale_order", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="direct_sale", to="core.saleorder")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="direct_sales", to="core.warehouse")),
            ],
            options={
                "ordering": ["-created_at", "-pk"],
                "indexes": [
                    models.Index(fields=["company", "branch", "status"], name="gs_ds_scope_status_idx"),
                    models.Index(fields=["warehouse", "status"], name="gs_ds_warehouse_status_idx"),
                ],
            },
        ),
    ]
