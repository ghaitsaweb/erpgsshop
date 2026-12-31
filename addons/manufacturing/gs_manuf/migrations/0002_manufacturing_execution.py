import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_operations", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="manufacturingorder",
            name="actual_quantity",
            field=models.DecimalField(decimal_places=3, default=0, max_digits=18),
        ),
        migrations.AddField(
            model_name="manufacturingorder",
            name="completed_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="manufacturingorder",
            name="confirmed_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="manufacturingorder",
            name="material_cost",
            field=models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18),
        ),
        migrations.AddField(
            model_name="manufacturingorder",
            name="output_stock_move",
            field=models.OneToOneField(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="manufacturing_output_order",
                to="core.stockmove",
            ),
        ),
        migrations.AddField(
            model_name="manufacturingorder",
            name="started_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.CreateModel(
            name="ManufacturingOrderMaterial",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("required_quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("consumed_quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("unit_cost", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("bom_line", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_materials", to="gsshop_operations.billofmaterialline")),
                ("component", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_order_materials", to="core.product")),
                ("manufacturing_order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="materials", to="gsshop_operations.manufacturingorder")),
                ("stock_move", models.OneToOneField(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_material", to="core.stockmove")),
            ],
            options={"ordering": ["manufacturing_order_id", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingordermaterial",
            constraint=models.UniqueConstraint(fields=("manufacturing_order", "bom_line"), name="unique_manufacturing_material_bom_line"),
        ),
        migrations.AddConstraint(
            model_name="manufacturingordermaterial",
            constraint=models.CheckConstraint(condition=models.Q(required_quantity__gt=0), name="manufacturing_material_required_positive"),
        ),
        migrations.AddConstraint(
            model_name="manufacturingordermaterial",
            constraint=models.CheckConstraint(condition=models.Q(consumed_quantity__gte=0), name="manufacturing_material_consumed_nonnegative"),
        ),
    ]

