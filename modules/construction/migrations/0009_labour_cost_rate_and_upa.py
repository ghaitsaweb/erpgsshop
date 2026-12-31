# Generated manually for HMX Construction Labour Cost Rate and UPA parity.

import django.db.models.deletion
from django.db import migrations, models
import django.core.validators
import django.utils.timezone
from decimal import Decimal


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_construction", "0008_hmx_construction_lifecycle_statuses"),
    ]

    operations = [
        migrations.CreateModel(
            name="ConstructionLabourCostRate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=64)),
                ("assigned_hours", models.DecimalField(decimal_places=2, default=0, max_digits=10)),
                ("original_rate", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("current_rate", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("total_est_cost", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("effective_date", models.DateField(blank=True, null=True)),
                ("adjustment_reason", models.TextField(blank=True)),
                ("rate_source", models.CharField(choices=[("cost_sheet", "Cost Sheet"), ("manual", "Manual"), ("override", "Override"), ("locked", "Locked"), ("archived", "Archived")], default="manual", max_length=20)),
                ("active", models.BooleanField(default=True)),
                ("notes", models.TextField(blank=True)),
                ("employee", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_labour_cost_rates", to="core.employee")),
                ("job_order", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="labour_cost_rates", to="gsshop_construction.constructionjoborder")),
                ("job_position", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_labour_cost_rates", to="gsshop_hr.jobposition")),
                ("project", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="labour_cost_rates", to="gsshop_operations.constructionproject")),
                ("worker_assignation", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="labour_cost_rate", to="gsshop_construction.constructiontaskworker")),
            ],
            options={
                "ordering": ["-created_at", "name"],
                "constraints": [models.UniqueConstraint(fields=("project", "name"), name="unique_construction_labour_cost_rate_name")],
            },
        ),
        migrations.CreateModel(
            name="ConstructionUPA",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=180)),
                ("description", models.TextField(blank=True)),
                ("work_qty", models.DecimalField(decimal_places=8, default=1, max_digits=18, validators=[django.core.validators.MinValueValidator(Decimal("0.00000001"))])),
                ("work_uom", models.CharField(default="Unit", max_length=24)),
                ("amount", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("active", "Active"), ("archived", "Archived")], default="draft", max_length=16)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="construction_upas", to="core.company")),
            ],
            options={
                "ordering": ["name"],
                "constraints": [models.UniqueConstraint(fields=("company", "name"), name="unique_construction_upa_name")],
            },
        ),
        migrations.CreateModel(
            name="ConstructionLabourCostRateHistory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("previous_rate", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("new_rate", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("effective_date", models.DateField(default=django.utils.timezone.localdate)),
                ("reason", models.TextField()),
                ("labour_cost_rate", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="history", to="gsshop_construction.constructionlabourcostrate")),
            ],
            options={"ordering": ["-effective_date", "-id"]},
        ),
        migrations.CreateModel(
            name="ConstructionUPALine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("cost_category", models.CharField(choices=[("material", "Material"), ("labour", "Labour"), ("equipment", "Equipment"), ("subcontract", "Subcontract"), ("facility", "Facility"), ("other", "Other")], default="material", max_length=16)),
                ("input_type", models.CharField(choices=[("product", "Product"), ("manual", "Manual")], default="product", max_length=16)),
                ("description", models.CharField(max_length=240)),
                ("ownership", models.CharField(choices=[("owned", "Owned"), ("rented", "Rented"), ("subcontract", "Subcontract")], default="owned", max_length=16)),
                ("quantity", models.DecimalField(decimal_places=3, default=1, max_digits=18)),
                ("unit", models.CharField(default="Unit", max_length=24)),
                ("unit_rate", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("amount", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("notes", models.TextField(blank=True)),
                ("job_position", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_upa_lines", to="gsshop_hr.jobposition")),
                ("product", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_upa_lines", to="core.product")),
                ("upa", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gsshop_construction.constructionupa")),
                ("vendor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_upa_lines", to="core.contact")),
            ],
            options={"ordering": ["upa", "sequence", "id"]},
        ),
    ]
