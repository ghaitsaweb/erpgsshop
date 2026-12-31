import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_master_sale", "0003_hmx_sales_controls"),
    ]

    operations = [
        migrations.CreateModel(
            name="SalesCustomerSegment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("name", models.CharField(max_length=120)),
                ("segment_type", models.CharField(choices=[("category", "Customer Category"), ("rfm", "RFM Segment")], default="category", max_length=12)),
                ("recency_score", models.PositiveIntegerField(default=0)),
                ("frequency_score", models.PositiveIntegerField(default=0)),
                ("monetary_score", models.PositiveIntegerField(default=0)),
                ("active", models.BooleanField(default=True)),
                ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="sales_customer_segments", to="core.company")),
                ("customers", models.ManyToManyField(blank=True, related_name="sales_customer_segments", to="core.contact")),
            ],
            options={"ordering": ["company_id", "name", "pk"], "constraints": [models.UniqueConstraint(fields=("company", "code"), name="gs_sale_customer_segment_code")]},
        ),
        migrations.CreateModel(
            name="SalesProductCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("name", models.CharField(max_length=120)),
                ("active", models.BooleanField(default=True)),
                ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="sales_product_categories", to="core.company")),
                ("products", models.ManyToManyField(blank=True, related_name="sales_product_categories", to="core.product")),
            ],
            options={"ordering": ["company_id", "name", "pk"], "constraints": [models.UniqueConstraint(fields=("company", "code"), name="gs_sale_product_category_code")]},
        ),
        migrations.AddField(model_name="salespricelist", name="customer_segments", field=models.ManyToManyField(blank=True, related_name="sales_pricelists", to="gs_master_sale.salescustomersegment")),
        migrations.AddField(model_name="salespricelist", name="product_categories", field=models.ManyToManyField(blank=True, related_name="sales_pricelists", to="gs_master_sale.salesproductcategory")),
        migrations.AddField(model_name="salespromotion", name="customer_segments", field=models.ManyToManyField(blank=True, related_name="sales_promotions", to="gs_master_sale.salescustomersegment")),
        migrations.AddField(model_name="salespromotion", name="loyalty_tiers", field=models.ManyToManyField(blank=True, related_name="sales_promotions", to="gs_master_sale.salesloyaltytier")),
        migrations.AddField(model_name="salespromotion", name="product_categories", field=models.ManyToManyField(blank=True, related_name="sales_promotions", to="gs_master_sale.salesproductcategory")),
        migrations.CreateModel(
            name="SalesLoyaltyReward",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=120)),
                ("points_cost", models.DecimalField(decimal_places=2, max_digits=18)),
                ("reward_type", models.CharField(choices=[("discount", "Discount"), ("free_product", "Free Product"), ("voucher", "Voucher")], default="discount", max_length=16)),
                ("value", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("voucher_prefix", models.CharField(blank=True, max_length=20)),
                ("active", models.BooleanField(default=True)),
                ("notes", models.TextField(blank=True)),
                ("product", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="sales_loyalty_rewards", to="core.product")),
                ("program", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rewards", to="gs_master_sale.salesloyaltyprogram")),
            ],
            options={"ordering": ["program_id", "name", "pk"]},
        ),
    ]
