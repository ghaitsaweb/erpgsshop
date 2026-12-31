import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_master_sale", "0001_pricelist_item_repair"),
        ("organization", "0002_recordorganizationscope"),
    ]

    operations = [
        migrations.RenameField(model_name="salespricelist", old_name="valid_from", new_name="start_date"),
        migrations.RenameField(model_name="salespricelist", old_name="valid_to", new_name="end_date"),
        migrations.AddField(model_name="salespricelist", name="branch", field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="sales_pricelists", to="organization.branch")),
        migrations.AddField(model_name="salespricelist", name="status", field=models.CharField(choices=[("draft", "Draft"), ("to_approve", "Waiting for Approval"), ("approved", "Confirmed"), ("cancelled", "Cancelled"), ("rejected", "Rejected")], default="draft", max_length=16)),
        migrations.AddField(model_name="salespricelist", name="is_pinned", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="salespricelist", name="product_selection", field=models.CharField(choices=[("variant", "Variant"), ("product", "Product"), ("category", "Category"), ("all", "All Products")], default="variant", max_length=16)),
        migrations.AddField(model_name="salespricelist", name="config_mode", field=models.CharField(choices=[("simple", "Simple"), ("advanced", "Advanced")], default="simple", max_length=16)),
        migrations.AddField(model_name="salespricelist", name="applied_to", field=models.CharField(choices=[("all", "All Customers"), ("category", "Customer Category"), ("customer", "Selected Customer"), ("loyalty_tier", "Loyalty Tier"), ("rfm", "RFM Segment")], default="all", max_length=16)),
        migrations.AddField(model_name="salespricelist", name="based_on", field=models.CharField(choices=[("fixed", "Fixed Price"), ("sales", "Sales Price"), ("cost", "Cost Price")], default="fixed", max_length=12)),
        migrations.AddField(model_name="salespricelist", name="min_quantity", field=models.DecimalField(blank=True, decimal_places=3, max_digits=18, null=True)),
        migrations.AddField(model_name="salespricelist", name="min_margin", field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name="salespricelist", name="max_margin", field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name="salespricelist", name="fixed_price", field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
        migrations.AddField(model_name="salespricelist", name="sales_price", field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
        migrations.AddField(model_name="salespricelist", name="cost_price", field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
        migrations.AddField(model_name="salespricelist", name="surcharge", field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name="salespricelist", name="price", field=models.DecimalField(decimal_places=2, default=0, max_digits=18)),
        migrations.AddField(model_name="salespricelistitem", name="based_on", field=models.CharField(choices=[("fixed", "Fixed Price"), ("sales", "Sales Price"), ("cost", "Cost Price")], default="fixed", max_length=12)),
        migrations.AddField(model_name="salespricelistitem", name="fixed_price", field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
        migrations.AddField(model_name="salespricelistitem", name="sales_price", field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
        migrations.AddField(model_name="salespricelistitem", name="cost_price", field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
        migrations.AddField(model_name="salespricelistitem", name="surcharge", field=models.CharField(blank=True, max_length=20)),
    ]
