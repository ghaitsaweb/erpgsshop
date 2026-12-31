import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_master_sale", "0005_customer_target_segments"),
    ]

    operations = [
        migrations.AddField(
            model_name="salespromotion",
            name="voucher_required",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="SalesPromotionRule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("rule_type", models.CharField(choices=[("minimum_amount", "Minimum Amount"), ("minimum_quantity", "Minimum Quantity"), ("product", "Product"), ("customer_segment", "Customer Segment"), ("loyalty_tier", "Loyalty Tier")], max_length=24)),
                ("minimum_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("minimum_quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("active", models.BooleanField(default=True)),
                ("notes", models.TextField(blank=True)),
                ("customer_segment", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="sales_promotion_rules", to="gs_master_sale.salescustomersegment")),
                ("loyalty_tier", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="sales_promotion_rules", to="gs_master_sale.salesloyaltytier")),
                ("product", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="sales_promotion_rules", to="core.product")),
                ("promotion", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rules", to="gs_master_sale.salespromotion")),
            ],
            options={"ordering": ["promotion_id", "sequence", "pk"]},
        ),
        migrations.CreateModel(
            name="SalesPromotionVoucher",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=80, unique=True)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("active", "Active"), ("used", "Used"), ("expired", "Expired"), ("cancelled", "Cancelled")], default="active", max_length=12)),
                ("valid_from", models.DateField(blank=True, null=True)),
                ("valid_to", models.DateField(blank=True, null=True)),
                ("usage_limit", models.PositiveIntegerField(default=1)),
                ("used_count", models.PositiveIntegerField(default=0, editable=False)),
                ("active", models.BooleanField(default=True)),
                ("notes", models.TextField(blank=True)),
                ("customer", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="sales_promotion_vouchers", to="core.contact")),
                ("promotion", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="vouchers", to="gs_master_sale.salespromotion")),
            ],
            options={"ordering": ["promotion_id", "code", "pk"]},
        ),
    ]
