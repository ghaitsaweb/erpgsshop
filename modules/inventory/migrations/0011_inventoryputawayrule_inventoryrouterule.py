import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0020_employee_categories"),
        ("gsshop_inventory", "0010_inventoryreplenishmentsnapshot_inventory_transfer"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryPutawayRule",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("priority", models.PositiveIntegerField(default=100)),
                ("active", models.BooleanField(db_index=True, default=True)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_putaway_rules",
                        to="core.company",
                    ),
                ),
                (
                    "destination_location",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_putaway_rules",
                        to="gsshop_inventory.inventorylocation",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_putaway_rules",
                        to="core.product",
                    ),
                ),
                (
                    "warehouse",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_putaway_rules",
                        to="core.warehouse",
                    ),
                ),
            ],
            options={
                "ordering": ["priority", "pk"],
                "indexes": [
                    models.Index(
                        fields=["company", "warehouse", "active", "priority"],
                        name="inv_putaway_scope_idx",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="InventoryRouteRule",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("name", models.CharField(max_length=120)),
                (
                    "route_type",
                    models.CharField(
                        choices=[
                            ("receipt_putaway", "Receipt Put-away"),
                            ("internal_pull", "Internal Pull"),
                            ("cross_dock", "Cross Dock"),
                        ],
                        max_length=24,
                    ),
                ),
                ("sequence", models.PositiveIntegerField(default=100)),
                ("active", models.BooleanField(db_index=True, default=True)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_route_rules",
                        to="core.company",
                    ),
                ),
                (
                    "destination_location",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="destination_inventory_route_rules",
                        to="gsshop_inventory.inventorylocation",
                    ),
                ),
                (
                    "source_location",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="source_inventory_route_rules",
                        to="gsshop_inventory.inventorylocation",
                    ),
                ),
                (
                    "warehouse",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="inventory_route_rules",
                        to="core.warehouse",
                    ),
                ),
            ],
            options={
                "ordering": ["sequence", "code", "pk"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("company", "warehouse", "code"),
                        name="unique_inventory_route_rule_code",
                    )
                ],
            },
        ),
    ]
