"""Asset Register parity fields and audit tables.

The historical ``gsshop_operations`` migration label is retained deliberately;
the Asset implementation itself is owned by ``addons.assets.gs_assets``.
"""

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_operations", "0007_manufacturing_traceability_finance"),
        ("organization", "0002_recordorganizationscope"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AssetCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("name", models.CharField(max_length=160)),
                ("prefix", models.CharField(blank=True, max_length=12)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="asset_categories", to="core.company")),
                ("parent", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="children", to="gsshop_operations.assetcategory")),
            ],
            options={"db_table": "gsshop_operations_asset_category", "ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="FacilityArea",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("name", models.CharField(max_length=160)),
                ("active", models.BooleanField(default=True)),
                ("branch", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="asset_facility_areas", to="organization.branch")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="asset_facility_areas", to="core.company")),
                ("parent", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="children", to="gsshop_operations.facilityarea")),
            ],
            options={"db_table": "gsshop_operations_facility_area", "ordering": ["name"]},
        ),
        migrations.AddField(
            model_name="asset",
            name="active",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="asset",
            name="asset_category",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="assets", to="gsshop_operations.assetcategory"),
        ),
        migrations.AddField(
            model_name="asset",
            name="barcode_image",
            field=models.FileField(blank=True, upload_to="assets/barcodes/"),
        ),
        migrations.AddField(
            model_name="asset",
            name="branch",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="assets", to="organization.branch"),
        ),
        migrations.AddField(
            model_name="asset",
            name="description",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="asset",
            name="disposed_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="asset",
            name="facility_area",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="assets", to="gsshop_operations.facilityarea"),
        ),
        migrations.AddField(
            model_name="asset",
            name="held_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="held_assets", to="core.employee"),
        ),
        migrations.AddField(
            model_name="asset",
            name="image",
            field=models.ImageField(blank=True, null=True, upload_to="assets/images/"),
        ),
        migrations.AddField(
            model_name="asset",
            name="model",
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name="asset",
            name="owner",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="owned_assets", to="core.contact"),
        ),
        migrations.AddField(
            model_name="asset",
            name="parent_asset",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="parts", to="gsshop_operations.asset"),
        ),
        migrations.AddField(
            model_name="asset",
            name="pic",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="pic_assets", to="core.employee"),
        ),
        migrations.AddField(
            model_name="asset",
            name="qr_code",
            field=models.FileField(blank=True, upload_to="assets/qrcodes/"),
        ),
        migrations.AddField(
            model_name="asset",
            name="qr_token",
            field=models.CharField(blank=True, editable=False, max_length=36),
        ),
        migrations.AddField(
            model_name="asset",
            name="rfid",
            field=models.CharField(blank=True, max_length=128),
        ),
        migrations.AddField(
            model_name="asset",
            name="serial_number",
            field=models.CharField(blank=True, max_length=128),
        ),
        migrations.AddField(
            model_name="asset",
            name="sold_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="asset",
            name="state",
            field=models.CharField(choices=[("draft", "Draft"), ("operational", "Operational"), ("breakdown", "Breakdown"), ("maintenance", "Under Maintenance"), ("disposal", "Disposal"), ("sold", "Sold"), ("cancelled", "Cancelled")], db_index=True, default="operational", max_length=16),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="asset",
            name="code",
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.CreateModel(
            name="AssetStateLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("state_from", models.CharField(blank=True, max_length=16)),
                ("state_to", models.CharField(max_length=16)),
                ("source", models.CharField(default="asset_workflow", max_length=80)),
                ("note", models.TextField(blank=True)),
                ("asset", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="state_logs", to="gsshop_operations.asset")),
                ("changed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="asset_state_changes", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "gsshop_operations_asset_state_log", "ordering": ["-created_at", "-id"]},
        ),
        migrations.CreateModel(
            name="AssetCustodyHistory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("effective_date", models.DateField()),
                ("source", models.CharField(default="asset_record", max_length=80)),
                ("reason", models.TextField(blank=True)),
                ("asset", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="custody_history", to="gsshop_operations.asset")),
                ("assigned_employee", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="asset_assignment_history", to="core.employee")),
                ("new_facility_area", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="asset_location_history", to="gsshop_operations.facilityarea")),
                ("new_held_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="asset_held_history", to="core.employee")),
                ("new_parent_asset", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="asset_parent_history", to="gsshop_operations.asset")),
                ("new_pic", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="asset_pic_history", to="core.employee")),
                ("previous_assigned_employee", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="previous_asset_assignments", to="core.employee")),
                ("previous_facility_area", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="previous_asset_locations", to="gsshop_operations.facilityarea")),
                ("previous_held_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="previous_held_assets", to="core.employee")),
                ("previous_parent_asset", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="previous_asset_parent_history", to="gsshop_operations.asset")),
                ("previous_pic", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="previous_asset_pics", to="core.employee")),
            ],
            options={"db_table": "gsshop_operations_asset_custody_history", "ordering": ["-effective_date", "-id"]},
        ),
        migrations.CreateModel(
            name="AssetImage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(blank=True, max_length=160)),
                ("image", models.ImageField(upload_to="assets/gallery/")),
                ("description", models.TextField(blank=True)),
                ("is_default", models.BooleanField(default=False)),
                ("asset", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="images", to="gsshop_operations.asset")),
            ],
            options={"db_table": "gsshop_operations_asset_image", "ordering": ["-is_default", "id"]},
        ),
        migrations.CreateModel(
            name="AssetDocument",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=160)),
                ("file", models.FileField(upload_to="assets/documents/")),
                ("expiry_date", models.DateField(blank=True, null=True)),
                ("alert_days", models.PositiveIntegerField(default=30)),
                ("active", models.BooleanField(default=True)),
                ("asset", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="documents", to="gsshop_operations.asset")),
            ],
            options={"db_table": "gsshop_operations_asset_document", "ordering": ["expiry_date", "name"]},
        ),
        migrations.AddConstraint(
            model_name="asset",
            constraint=models.UniqueConstraint(condition=~models.Q(("serial_number", "")), fields=("company", "serial_number"), name="unique_asset_serial_per_company"),
        ),
        migrations.AddConstraint(
            model_name="asset",
            constraint=models.UniqueConstraint(condition=~models.Q(("rfid", "")), fields=("company", "rfid"), name="unique_asset_rfid_per_company"),
        ),
        migrations.AddConstraint(
            model_name="assetcategory",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_asset_category_code_per_company"),
        ),
        migrations.AddConstraint(
            model_name="facilityarea",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_asset_facility_area_code_per_company"),
        ),
        migrations.AddIndex(
            model_name="asset",
            index=models.Index(fields=["company", "state"], name="asset_company_state_idx"),
        ),
        migrations.AddIndex(
            model_name="asset",
            index=models.Index(fields=["company", "facility_area"], name="asset_company_area_idx"),
        ),
    ]
