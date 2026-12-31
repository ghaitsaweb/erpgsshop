import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("gsshop_inventory", "0026_inventorypickingbatch_approval_status"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryScannerDevice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=120)),
                ("device_uuid", models.CharField(editable=False, max_length=64, unique=True)),
                ("token_prefix", models.CharField(db_index=True, editable=False, max_length=16)),
                ("token_digest", models.CharField(editable=False, max_length=256)),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("last_seen_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("branch", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_scanner_devices", to="organization.branch")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_scanner_devices", to="core.company")),
                ("operator", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_scanner_devices", to=settings.AUTH_USER_MODEL)),
                ("warehouse", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="inventory_scanner_devices", to="core.warehouse")),
            ],
            options={
                "ordering": ["company_id", "code", "pk"],
                "indexes": [
                    models.Index(fields=["company", "warehouse", "active"], name="inv_scanner_device_scope_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=["company", "code"], name="unique_inventory_scanner_device_code"),
                ],
            },
        ),
    ]

