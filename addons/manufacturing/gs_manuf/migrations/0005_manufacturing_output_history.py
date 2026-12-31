import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_operations", "0004_manufacturing_other_operations"),
    ]

    operations = [
        migrations.CreateModel(
            name="ManufacturingOutput",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("kind", models.CharField(choices=[("primary", "Primary Output"), ("byproduct", "Byproduct")], db_index=True, default="primary", max_length=16)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("produced_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("byproduct", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="output_history", to="gsshop_operations.manufacturingbyproduct")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manufacturing_outputs", to=settings.AUTH_USER_MODEL)),
                ("manufacturing_order", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="output_history", to="gsshop_operations.manufacturingorder")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_outputs", to="core.product")),
                ("stock_move", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_output_history", to="core.stockmove")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_outputs", to="core.warehouse")),
            ],
            options={"ordering": ["manufacturing_order_id", "produced_at", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingoutput",
            constraint=models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_output_quantity_positive"),
        ),
    ]

