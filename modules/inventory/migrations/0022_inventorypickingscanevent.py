import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_inventory", "0021_inventoryscannerprofile"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryPickingScanEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("uom", models.CharField(max_length=24)),
                ("client_request_id", models.CharField(db_index=True, max_length=128)),
                ("scanned_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("is_undone", models.BooleanField(db_index=True, default=False)),
                ("undone_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("undo_reason", models.CharField(blank=True, editable=False, max_length=255)),
                ("undo_request_id", models.CharField(blank=True, db_index=True, editable=False, max_length=128)),
                (
                    "operator",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_picking_scan_events",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "picking",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scan_events",
                        to="gsshop_inventory.inventorypicking",
                    ),
                ),
                (
                    "picking_line",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="scan_events",
                        to="gsshop_inventory.inventorypickingline",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_picking_scan_events",
                        to="core.product",
                    ),
                ),
                (
                    "lot",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_picking_scan_events",
                        to="gsshop_inventory.inventorylotserial",
                    ),
                ),
                (
                    "undone_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        editable=False,
                        related_name="undone_inventory_picking_scan_events",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-scanned_at", "-pk"],
                "indexes": [
                    models.Index(fields=["picking", "is_undone", "scanned_at"], name="inv_pick_scan_event_idx"),
                    models.Index(fields=["operator", "client_request_id"], name="inv_pick_scan_request_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=["operator", "client_request_id"],
                        condition=models.Q(is_undone=False),
                        name="unique_inventory_pick_scan_request",
                    ),
                ],
            },
        ),
    ]
