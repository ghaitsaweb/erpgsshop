import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_finance", "0014_journalentry_branch"),
        ("gsshop_inventory", "0021_inventoryscannerprofile"),
        ("gsshop_operations", "0006_manufacturing_planning_scheduling"),
    ]

    operations = [
        migrations.AddField(
            model_name="manufacturingoutput",
            name="lot",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="manufacturing_outputs",
                to="gsshop_inventory.inventorylotserial",
            ),
        ),
        migrations.AddField(
            model_name="manufacturingorder",
            name="output_lot",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="manufacturing_output_orders",
                to="gsshop_inventory.inventorylotserial",
            ),
        ),
        migrations.AddField(
            model_name="manufacturingscrap",
            name="lot",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="manufacturing_scrap",
                to="gsshop_inventory.inventorylotserial",
            ),
        ),
        migrations.AddField(
            model_name="manufacturingscrap",
            name="reversal_stock_move",
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_scrap_reversal", to="core.stockmove"),
        ),
        migrations.AddField(
            model_name="manufacturingscrap",
            name="quality_inspection",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manufacturing_scrap_records", to="gsshop_operations.qualityinspection"),
        ),
        migrations.AddField(
            model_name="manufacturingunbuildorder",
            name="lot",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="manufacturing_unbuild_orders",
                to="gsshop_inventory.inventorylotserial",
            ),
        ),
        migrations.AddField(
            model_name="manufacturingunbuildorder",
            name="reversed_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="manufacturingunbuildorder",
            name="quality_inspection",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manufacturing_unbuild_orders", to="gsshop_operations.qualityinspection"),
        ),
        migrations.CreateModel(
            name="ManufacturingUnbuildMove",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("kind", models.CharField(choices=[("finished_reversal", "Finished Product Reversal"), ("component_recovery", "Component Recovery")], max_length=24)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("lot", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_unbuild_moves", to="gsshop_inventory.inventorylotserial")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_unbuild_moves", to="core.product")),
                ("stock_move", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_unbuild_move", to="core.stockmove")),
                ("reversal_of", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="reversal_moves", to="gsshop_operations.manufacturingunbuildmove")),
                ("unbuild_order", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="stock_evidence", to="gsshop_operations.manufacturingunbuildorder")),
            ],
            options={"ordering": ["unbuild_order_id", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingunbuildmove",
            constraint=models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_unbuild_move_quantity_positive"),
        ),
        migrations.AddField(
            model_name="manufacturingreworkorder",
            name="actual_quantity",
            field=models.DecimalField(decimal_places=3, default=0, editable=False, max_digits=18),
        ),
        migrations.AddField(
            model_name="manufacturingreworkorder",
            name="input_stock_move",
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_rework_input", to="core.stockmove"),
        ),
        migrations.AddField(
            model_name="manufacturingreworkorder",
            name="output_stock_move",
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_rework_output", to="core.stockmove"),
        ),
        migrations.CreateModel(
            name="ManufacturingReworkMaterial",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("required_quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("consumed_quantity", models.DecimalField(decimal_places=3, default=0, editable=False, max_digits=18)),
                ("unit_cost", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("component", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_rework_materials", to="core.product")),
                ("rework_order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="materials", to="gsshop_operations.manufacturingreworkorder")),
                ("reservation", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_rework_material", to="gsshop_inventory.inventoryreservation")),
                ("stock_move", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_rework_material", to="core.stockmove")),
            ],
            options={"ordering": ["rework_order_id", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingreworkmaterial",
            constraint=models.UniqueConstraint(fields=("rework_order", "component"), name="unique_mfg_rework_material"),
        ),
        migrations.AddConstraint(
            model_name="manufacturingreworkmaterial",
            constraint=models.CheckConstraint(condition=models.Q(required_quantity__gt=0), name="mfg_rework_material_required_positive"),
        ),
        migrations.AddField(
            model_name="manufacturingplanline",
            name="demand_source",
            field=models.CharField(choices=[("manual", "Manual"), ("sales", "Sales")], default="manual", max_length=16),
        ),
        migrations.AddField(
            model_name="manufacturingplanline",
            name="source_reference",
            field=models.CharField(blank=True, max_length=80),
        ),
        migrations.AddField(
            model_name="manufacturingcostactualization",
            name="journal_entry",
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_cost_actualization", to="gsshop_finance.journalentry"),
        ),
        migrations.AddField(
            model_name="manufacturingmasterschedule",
            name="manufacturing_order",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="master_schedule_lines",
                to="gsshop_operations.manufacturingorder",
            ),
        ),
    ]

