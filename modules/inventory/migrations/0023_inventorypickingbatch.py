import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0022_inventorypickingscanevent"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryPickingBatch",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reference", models.CharField(max_length=80)),
                ("batch_type", models.CharField(choices=[("picking", "Batch Picking"), ("packing", "Batch Packing")], db_index=True, default="picking", max_length=12)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("confirmed", "Confirmed"), ("ready", "Ready"), ("done", "Done"), ("cancelled", "Cancelled")], db_index=True, default="draft", max_length=16)),
                ("confirmed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("completed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("cancelled_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("branch", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_picking_batches", to="organization.branch")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_picking_batches", to="core.company")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_picking_batches", to="core.warehouse")),
                ("responsible", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="responsible_inventory_picking_batches", to=settings.AUTH_USER_MODEL)),
                ("confirmed_by", models.ForeignKey(blank=True, null=True, editable=False, on_delete=django.db.models.deletion.PROTECT, related_name="confirmed_inventory_picking_batches", to=settings.AUTH_USER_MODEL)),
                ("completed_by", models.ForeignKey(blank=True, null=True, editable=False, on_delete=django.db.models.deletion.PROTECT, related_name="completed_inventory_picking_batches", to=settings.AUTH_USER_MODEL)),
                ("cancelled_by", models.ForeignKey(blank=True, null=True, editable=False, on_delete=django.db.models.deletion.PROTECT, related_name="cancelled_inventory_picking_batches", to=settings.AUTH_USER_MODEL)),
                ("pickings", models.ManyToManyField(blank=True, related_name="inventory_picking_batches", to="gsshop_inventory.inventorypicking")),
            ],
            options={
                "ordering": ["-created_at", "reference", "pk"],
                "indexes": [
                    models.Index(fields=["company", "branch", "warehouse", "status"], name="inv_pick_batch_scope_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=["company", "reference"], name="unique_inventory_picking_batch_reference"),
                ],
            },
        ),
        migrations.AddField(
            model_name="inventorypickingscanevent",
            name="batch",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="scan_events", to="gsshop_inventory.inventorypickingbatch"),
        ),
    ]
