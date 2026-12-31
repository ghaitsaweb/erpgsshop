import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_master_sale", "0013_commission_reversal")]

    operations = [
        migrations.CreateModel(
            name="SalesPromotionVoucherBatch",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=120)),
                ("code_prefix", models.CharField(max_length=20)),
                ("quantity", models.PositiveIntegerField(default=0)),
                ("generated_count", models.PositiveIntegerField(default=0, editable=False)),
                ("state", models.CharField(choices=[("draft", "Draft"), ("active", "Active"), ("closed", "Closed"), ("cancelled", "Cancelled")], default="draft", max_length=12)),
                ("valid_from", models.DateField(blank=True, null=True)),
                ("valid_to", models.DateField(blank=True, null=True)),
                ("usage_limit", models.PositiveIntegerField(default=1)),
                ("active", models.BooleanField(default=True)),
                ("notes", models.TextField(blank=True)),
                ("promotion", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="voucher_batches", to="gs_master_sale.salespromotion")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddField(
            model_name="salespromotionvoucher",
            name="batch",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="vouchers", to="gs_master_sale.salespromotionvoucherbatch"),
        ),
    ]
