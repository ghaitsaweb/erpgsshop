import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0021_inventoryscannerprofile"),
        ("gsshop_operations", "0003_hmx_manufacturing_execution"),
    ]

    operations = [
        migrations.AddField(
            model_name="manufacturingordermaterial",
            name="lot",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_materials", to="gsshop_inventory.inventorylotserial"),
        ),
        migrations.CreateModel(
            name="ManufacturingMaterialConsumption",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("unit_cost", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("consumed_at", models.DateTimeField(db_index=True)),
                ("material", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="consumption_history", to="gsshop_operations.manufacturingordermaterial")),
                ("reservation", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_consumptions", to="gsshop_inventory.inventoryreservation")),
                ("stock_move", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_consumptions", to="core.stockmove")),
            ],
            options={"ordering": ["material_id", "consumed_at", "pk"]},
        ),
        migrations.AddConstraint(model_name="manufacturingmaterialconsumption", constraint=models.UniqueConstraint(fields=("reservation", "stock_move"), name="unique_mfg_consumption_move")),
        migrations.AddConstraint(model_name="manufacturingmaterialconsumption", constraint=models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_consumption_quantity_positive")),
        migrations.CreateModel(
            name="ManufacturingScrap",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("reason", models.CharField(max_length=160)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("posted", "Posted"), ("cancelled", "Cancelled")], db_index=True, default="draft", max_length=16)),
                ("posted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_scrap", to="core.company")),
                ("job_order", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="scrap_lines", to="gsshop_operations.manufacturingjoborder")),
                ("manufacturing_order", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="scrap_lines", to="gsshop_operations.manufacturingorder")),
                ("material", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="scrap_lines", to="gsshop_operations.manufacturingordermaterial")),
                ("posted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="posted_manufacturing_scrap", to="auth.user")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_scrap", to="core.product")),
                ("stock_move", models.OneToOneField(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_scrap", to="core.stockmove")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_scrap", to="core.warehouse")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(model_name="manufacturingscrap", constraint=models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_scrap_quantity_positive")),
        migrations.CreateModel(
            name="ManufacturingUnbuildOrder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("number", models.CharField(max_length=40)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("confirmed", "Confirmed"), ("in_progress", "In Progress"), ("done", "Done"), ("cancelled", "Cancelled")], db_index=True, default="draft", max_length=16)),
                ("actual_quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("completed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("notes", models.TextField(blank=True)),
                ("bom", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="unbuild_orders", to="gsshop_operations.billofmaterial")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_unbuild_orders", to="core.company")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_unbuild_orders", to="core.product")),
                ("responsible", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="responsible_manufacturing_unbuild_orders", to="auth.user")),
                ("source_manufacturing_order", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="unbuild_orders", to="gsshop_operations.manufacturingorder")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_unbuild_orders", to="core.warehouse")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(model_name="manufacturingunbuildorder", constraint=models.UniqueConstraint(fields=("company", "number"), name="unique_mfg_unbuild_number_per_company")),
        migrations.AddConstraint(model_name="manufacturingunbuildorder", constraint=models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_unbuild_quantity_positive")),
        migrations.CreateModel(
            name="ManufacturingReworkOrder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("number", models.CharField(max_length=40)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("in_progress", "In Progress"), ("done", "Done"), ("cancelled", "Cancelled")], db_index=True, default="draft", max_length=16)),
                ("reason", models.TextField()),
                ("completed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_rework_orders", to="core.company")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_rework_orders", to="core.product")),
                ("source_manufacturing_order", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rework_orders", to="gsshop_operations.manufacturingorder")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_rework_orders", to="core.warehouse")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(model_name="manufacturingreworkorder", constraint=models.UniqueConstraint(fields=("company", "number"), name="unique_mfg_rework_number_per_company")),
        migrations.AddConstraint(model_name="manufacturingreworkorder", constraint=models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_rework_quantity_positive")),
    ]

