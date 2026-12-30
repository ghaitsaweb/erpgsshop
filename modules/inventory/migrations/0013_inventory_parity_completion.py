from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0020_employee_categories"),
        ("gsshop_finance", "0010_expenseclaim_payroll_payslip_line_and_more"),
        ("gsshop_inventory", "0012_inventoryvaluationsnapshot"),
        ("organization", "0002_recordorganizationscope"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorymovementdetail", name="ownership_type",
            field=models.CharField(default="company", max_length=16, choices=[("company", "Company Owned"), ("vendor", "Vendor Owned")]),
        ),
        migrations.AddField(
            model_name="inventorymovementdetail", name="owner_vendor",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_movement_details", to="core.contact"),
        ),
        migrations.AddField(
            model_name="inventoryreservation", name="ownership_type",
            field=models.CharField(default="company", max_length=16, choices=[("company", "Company Owned"), ("vendor", "Vendor Owned")]),
        ),
        migrations.AddField(
            model_name="inventoryreservation", name="owner_vendor",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_reservations", to="core.contact"),
        ),
        migrations.AddField(
            model_name="inventoryrouterule", name="intermediate_location",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="intermediate_inventory_route_rules", to="gsshop_inventory.inventorylocation"),
        ),
        migrations.AddField(
            model_name="inventorytransferline", name="ownership_type",
            field=models.CharField(default="company", max_length=16, choices=[("company", "Company Owned"), ("vendor", "Vendor Owned")]),
        ),
        migrations.AddField(
            model_name="inventorytransferline", name="owner_vendor",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_transfer_lines", to="core.contact"),
        ),
        migrations.CreateModel(
            name="InventoryCostLayer",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)),
                ("layer_date", models.DateField(db_index=True, default=django.utils.timezone.localdate)), ("source_type", models.CharField(default="stock_move", max_length=40)),
                ("reference", models.CharField(blank=True, max_length=100)), ("quantity", models.DecimalField(decimal_places=3, max_digits=18)), ("remaining_quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("unit_cost", models.DecimalField(decimal_places=6, default=0, max_digits=18)), ("total_cost", models.DecimalField(decimal_places=6, default=0, max_digits=24)), ("adjusted_amount", models.DecimalField(decimal_places=6, default=0, max_digits=24)),
                ("status", models.CharField(db_index=True, default="active", max_length=16, choices=[("active", "Active"), ("reversed", "Reversed")])),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_cost_layers", to="core.company")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_cost_layers", to="core.warehouse")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_cost_layers", to="core.product")),
                ("stock_move", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_cost_layer", to="core.stockmove")),
            ],
            options={"ordering": ["layer_date", "pk"]},
        ),
        migrations.CreateModel(
            name="InventoryLandedCost",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)),
                ("reference", models.CharField(max_length=80)), ("cost_date", models.DateField(default=django.utils.timezone.localdate)), ("allocation_method", models.CharField(default="quantity", max_length=16, choices=[("quantity", "By Quantity"), ("value", "By Existing Value"), ("equal", "Equal")])),
                ("total_amount", models.DecimalField(decimal_places=6, default=0, max_digits=24)), ("status", models.CharField(db_index=True, default="draft", max_length=16, choices=[("draft", "Draft"), ("posted", "Posted"), ("reversed", "Reversed")])),
                ("approval_status", models.CharField(db_index=True, default="approved", max_length=16, choices=[("approved", "Approved"), ("pending", "Pending Approval"), ("rejected", "Rejected")])), ("posted_at", models.DateTimeField(blank=True, null=True)), ("reversed_at", models.DateTimeField(blank=True, null=True)), ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_landed_costs", to="core.company")), ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_landed_costs", to="core.warehouse")),
                ("accounting_event", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_landed_costs", to="gsshop_finance.accountingintegrationevent")),
                ("posted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="posted_inventory_landed_costs", to=settings.AUTH_USER_MODEL)), ("reversed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="reversed_inventory_landed_costs", to=settings.AUTH_USER_MODEL)),
                ("reversal_of", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="reversal", to="gsshop_inventory.inventorylandedcost")),
            ],
            options={"ordering": ["-cost_date", "-pk"]},
        ),
        migrations.CreateModel(
            name="InventoryLandedCostLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("description", models.CharField(max_length=160)), ("amount", models.DecimalField(decimal_places=6, max_digits=24)), ("sequence", models.PositiveIntegerField(default=10)),
                ("landed_cost", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gsshop_inventory.inventorylandedcost")), ("expense_account", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_landed_cost_lines", to="gsshop_finance.account")),
            ], options={"ordering": ["sequence", "pk"]},
        ),
        migrations.CreateModel(
            name="InventoryLandedCostAllocation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("quantity", models.DecimalField(decimal_places=3, max_digits=18)), ("allocated_amount", models.DecimalField(decimal_places=6, default=0, max_digits=24)),
                ("landed_cost", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="allocations", to="gsshop_inventory.inventorylandedcost")), ("stock_move", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_landed_cost_allocations", to="core.stockmove")), ("cost_layer", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="landed_cost_allocations", to="gsshop_inventory.inventorycostlayer")),
            ], options={"ordering": ["landed_cost_id", "stock_move_id", "pk"]},
        ),
        migrations.CreateModel(
            name="InventoryValuationReconciliation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("reconciliation_date", models.DateField(db_index=True)), ("inventory_value", models.DecimalField(decimal_places=6, default=0, max_digits=24)), ("accounting_value", models.DecimalField(decimal_places=6, default=0, max_digits=24)), ("variance", models.DecimalField(decimal_places=6, default=0, max_digits=24)), ("status", models.CharField(db_index=True, default="matched", max_length=16, choices=[("matched", "Matched"), ("variance", "Variance")])), ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_reconciliations", to="core.company")), ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_reconciliations", to="core.warehouse")),
            ],
            options={"ordering": ["-reconciliation_date", "warehouse__code", "pk"]},
        ),
        migrations.CreateModel(
            name="InventoryRouteExecution",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("reference", models.CharField(max_length=80)), ("quantity", models.DecimalField(decimal_places=3, max_digits=18)), ("status", models.CharField(db_index=True, default="draft", max_length=16, choices=[("draft", "Draft"), ("in_progress", "In Progress"), ("done", "Done"), ("cancelled", "Cancelled")])), ("approval_status", models.CharField(db_index=True, default="approved", max_length=16, choices=[("approved", "Approved"), ("pending", "Pending Approval"), ("rejected", "Rejected")])), ("completed_at", models.DateTimeField(blank=True, null=True)), ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_route_executions", to="core.company")), ("branch", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_route_executions", to="organization.branch")), ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_route_executions", to="core.warehouse")), ("route_rule", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="executions", to="gsshop_inventory.inventoryrouterule")), ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_route_executions", to="core.product")), ("lot", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_route_executions", to="gsshop_inventory.inventorylotserial")), ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="created_inventory_route_executions", to=settings.AUTH_USER_MODEL)), ("completed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="completed_inventory_route_executions", to=settings.AUTH_USER_MODEL)),
            ], options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="InventoryRouteStep",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("sequence", models.PositiveIntegerField(default=10)), ("step_type", models.CharField(max_length=24)), ("status", models.CharField(db_index=True, default="pending", max_length=16, choices=[("pending", "Pending"), ("done", "Done"), ("cancelled", "Cancelled")])), ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("execution", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="steps", to="gsshop_inventory.inventoryrouteexecution")), ("source_location", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="route_step_sources", to="gsshop_inventory.inventorylocation")), ("destination_location", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="route_step_destinations", to="gsshop_inventory.inventorylocation")), ("source_stock_move", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_route_step_source", to="core.stockmove")), ("destination_stock_move", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_route_step_destination", to="core.stockmove")),
            ], options={"ordering": ["execution_id", "sequence", "pk"]},
        ),
        migrations.CreateModel(
            name="InventoryVendorReceipt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")), ("created_at", models.DateTimeField(auto_now_add=True)), ("updated_at", models.DateTimeField(auto_now=True)), ("reference", models.CharField(max_length=80)), ("receipt_date", models.DateField(default=django.utils.timezone.localdate)), ("quantity", models.DecimalField(decimal_places=3, max_digits=18)), ("unit_cost", models.DecimalField(decimal_places=6, default=0, max_digits=18)), ("status", models.CharField(db_index=True, default="draft", max_length=16, choices=[("draft", "Draft"), ("posted", "Posted"), ("reversed", "Reversed")])), ("posted_at", models.DateTimeField(blank=True, null=True)), ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_vendor_receipts", to="core.company")), ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_vendor_receipts", to="core.warehouse")), ("vendor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_vendor_receipts", to="core.contact")), ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_vendor_receipts", to="core.product")), ("location", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_vendor_receipts", to="gsshop_inventory.inventorylocation")), ("lot", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_vendor_receipts", to="gsshop_inventory.inventorylotserial")), ("stock_move", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_vendor_receipt", to="core.stockmove")), ("posted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="posted_inventory_vendor_receipts", to=settings.AUTH_USER_MODEL)),
            ], options={"ordering": ["-receipt_date", "-pk"]},
        ),
        migrations.AddIndex(model_name="inventorycostlayer", index=models.Index(fields=["company", "warehouse", "product", "status"], name="inv_cost_layer_scope_idx")),
        migrations.AddIndex(model_name="inventorylandedcost", index=models.Index(fields=["company", "warehouse", "status", "cost_date"], name="inv_landed_cost_scope_idx")),
        migrations.AddConstraint(model_name="inventorylandedcost", constraint=models.UniqueConstraint(fields=("company", "reference"), name="unique_inventory_landed_cost_reference")),
        migrations.AddConstraint(model_name="inventorylandedcostallocation", constraint=models.UniqueConstraint(fields=("landed_cost", "stock_move"), name="unique_inventory_landed_cost_allocation")),
        migrations.AddConstraint(model_name="inventoryrouteexecution", constraint=models.UniqueConstraint(fields=("company", "reference"), name="unique_inventory_route_execution_reference")),
        migrations.AddConstraint(model_name="inventoryroutestep", constraint=models.UniqueConstraint(fields=("execution", "sequence"), name="unique_inventory_route_step_sequence")),
        migrations.AddConstraint(model_name="inventoryvaluationreconciliation", constraint=models.UniqueConstraint(fields=("company", "warehouse", "reconciliation_date"), name="unique_inventory_reconciliation")),
        migrations.AddConstraint(model_name="inventoryvendorreceipt", constraint=models.UniqueConstraint(fields=("company", "reference"), name="unique_inventory_vendor_receipt_reference")),
    ]
