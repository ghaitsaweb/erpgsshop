import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("gsshop_inventory", "0027_inventoryscannerdevice"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryShipmentChain",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reference", models.CharField(max_length=80)),
                ("chain_version", models.CharField(choices=[("v1", "Two-step chain"), ("v2", "Three-step chain")], default="v2", max_length=4)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("ready", "Ready"), ("in_progress", "In Progress"), ("done", "Done"), ("cancelled", "Cancelled")], db_index=True, default="draft", max_length=16)),
                ("started_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("completed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("cancelled_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("branch", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_shipment_chains", to="organization.branch")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_shipment_chains", to="core.company")),
                ("delivery_picking", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="delivery_inventory_shipment_chains", to="gsshop_inventory.inventorypicking")),
                ("packing_picking", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="packing_inventory_shipment_chains", to="gsshop_inventory.inventorypicking")),
                ("responsible", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="responsible_inventory_shipment_chains", to=settings.AUTH_USER_MODEL)),
                ("source_picking", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="source_inventory_shipment_chains", to="gsshop_inventory.inventorypicking")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_shipment_chains", to="core.warehouse")),
            ],
            options={
                "ordering": ["-created_at", "reference", "pk"],
                "indexes": [models.Index(fields=["company", "warehouse", "status"], name="inv_ship_chain_scope_idx")],
                "constraints": [models.UniqueConstraint(fields=["company", "reference"], name="unique_inventory_shipment_chain_reference")],
            },
        ),
        migrations.CreateModel(
            name="InventoryShipmentChainLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveSmallIntegerField(default=1)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("chain", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gsshop_inventory.inventoryshipmentchain")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_shipment_chain_lines", to="core.product")),
                ("source_line", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="source_inventory_shipment_chain_lines", to="gsshop_inventory.inventorypickingline")),
                ("source_location", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_shipment_chain_lines", to="gsshop_inventory.inventorylocation")),
                ("source_picking", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="source_inventory_shipment_chain_lines", to="gsshop_inventory.inventorypicking")),
                ("target_line", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="target_inventory_shipment_chain_lines", to="gsshop_inventory.inventorypickingline")),
                ("target_picking", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="target_inventory_shipment_chain_lines", to="gsshop_inventory.inventorypicking")),
            ],
            options={
                "ordering": ["chain_id", "sequence", "pk"],
                "indexes": [models.Index(fields=["chain", "sequence"], name="inv_ship_chain_line_idx")],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(quantity__gt=0), name="inventory_ship_chain_qty_positive"),
                    models.UniqueConstraint(fields=["chain", "sequence", "source_line", "target_line"], name="unique_inventory_ship_chain_demand_pair"),
                ],
            },
        ),
    ]

