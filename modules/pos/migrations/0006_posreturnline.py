# Generated manually for line-level return and exchange tracking.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_pos", "0005_pospromotion_runtime_controls"),
    ]

    operations = [
        migrations.CreateModel(
            name="POSReturnLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("return_reference", models.CharField(max_length=64)),
                ("return_type", models.CharField(choices=[("void", "Void"), ("return", "Return"), ("exchange", "Exchange")], default="return", max_length=20)),
                ("quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("refund_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("replacement_quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("status", models.CharField(choices=[("authorized", "Authorized"), ("completed", "Completed"), ("cancelled", "Cancelled")], default="authorized", max_length=16)),
                ("notes", models.TextField(blank=True)),
                ("replacement_product", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="pos_replacement_lines", to="core.product")),
                ("source_line", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="return_lines", to="gsshop_pos.posorderline")),
                ("source_order", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="return_lines", to="gsshop_pos.posorder")),
            ],
            options={"ordering": ["-created_at", "id"]},
        ),
        migrations.AddConstraint(
            model_name="posreturnline",
            constraint=models.UniqueConstraint(fields=("return_reference", "source_line"), name="unique_pos_return_line_reference"),
        ),
    ]
