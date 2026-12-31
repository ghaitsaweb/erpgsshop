# Generated manually for HMX Construction labour planning, UPA scope links,
# and quantity/percentage progress entry parity.

import django.db.models.deletion
import django.core.validators
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


PM_TYPE_CHOICES = [("asset", "Asset"), ("equipment", "Equipment")]


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_construction", "0011_job_order_generation_receipt"),
        ("gsshop_hr", "0090_payrolldisbursement_audit_snapshot_posted_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="constructionprogresslog",
            name="entry_mode",
            field=models.CharField(choices=[("quantity", "Quantity"), ("percentage", "Percentage")], default="quantity", max_length=16),
        ),
        migrations.AddField(
            model_name="constructionprogresslog",
            name="input_percentage",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True, validators=[django.core.validators.MaxValueValidator(100)]),
        ),
        migrations.AddField(
            model_name="constructioncostsheetitem",
            name="upa_pick",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="picked_cost_sheet_items", to="gsshop_construction.constructionupa"),
        ),
        migrations.AddField(
            model_name="constructioncostsheetitem",
            name="upa_pick_coefficient",
            field=models.DecimalField(blank=True, decimal_places=6, max_digits=24, null=True),
        ),
        migrations.AddField(
            model_name="constructionjoborder",
            name="progress_entry_mode",
            field=models.CharField(choices=[("quantity", "Quantity"), ("percentage", "Percentage")], default="quantity", max_length=16),
        ),
        migrations.AddField(
            model_name="constructionbudgetchangeline",
            name="pm_type",
            field=models.CharField(blank=True, choices=PM_TYPE_CHOICES, max_length=20, null=True),
        ),
        migrations.AddField(
            model_name="constructionbudgetchangeline",
            name="current_effective_days",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="constructionbudgetchangeline",
            name="current_planned_manpower",
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddField(
            model_name="constructionbudgetchangeline",
            name="current_labour_hours_per_day",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5),
        ),
        migrations.AddField(
            model_name="constructionbudgetchangeline",
            name="new_effective_days",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="constructionbudgetchangeline",
            name="new_planned_manpower",
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddField(
            model_name="constructionbudgetchangeline",
            name="new_labour_hours_per_day",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5),
        ),
        migrations.AddField(
            model_name="constructionbudgetchangeline",
            name="current_planning_captured",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="constructionboqtemplatecostline",
            name="pm_type",
            field=models.CharField(blank=True, choices=PM_TYPE_CHOICES, max_length=20, null=True),
        ),
        migrations.AddField(
            model_name="constructionboqtemplatecostline",
            name="shift_master",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_template_cost_lines", to="gsshop_hr.shift"),
        ),
        migrations.AddField(
            model_name="constructionboqtemplatecostline",
            name="effective_days",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="constructionboqtemplatecostline",
            name="planned_manpower",
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddField(
            model_name="constructionboqtemplatecostline",
            name="labour_hours_per_day",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5),
        ),
        migrations.AddField(
            model_name="constructionboqcostline",
            name="pm_type",
            field=models.CharField(blank=True, choices=PM_TYPE_CHOICES, max_length=20, null=True),
        ),
        migrations.AddField(
            model_name="constructionboqcostline",
            name="shift_master",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_boq_cost_lines", to="gsshop_hr.shift"),
        ),
        migrations.AddField(
            model_name="constructionboqcostline",
            name="effective_days",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="constructionboqcostline",
            name="planned_manpower",
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddField(
            model_name="constructionboqcostline",
            name="labour_hours_per_day",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5),
        ),
        migrations.AddField(
            model_name="constructionupaline",
            name="pm_type",
            field=models.CharField(blank=True, choices=PM_TYPE_CHOICES, max_length=20, null=True),
        ),
        migrations.AddField(
            model_name="constructionupaline",
            name="shift_master",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_upa_lines", to="gsshop_hr.shift"),
        ),
        migrations.AddField(
            model_name="constructionupaline",
            name="effective_days",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="constructionupaline",
            name="planned_manpower",
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddField(
            model_name="constructionupaline",
            name="labour_hours_per_day",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5),
        ),
        migrations.AddField(
            model_name="constructionupaline",
            name="work_package",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_upa_lines", to="gsshop_operations.workpackage"),
        ),
        migrations.CreateModel(
            name="ConstructionUPAAttachment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("initial_coefficient", models.DecimalField(decimal_places=6, max_digits=24)),
                ("upa_coefficient", models.DecimalField(decimal_places=6, max_digits=24)),
                ("snapshot_name", models.CharField(max_length=180)),
                ("snapshot_work_qty", models.DecimalField(decimal_places=8, max_digits=18)),
                ("snapshot_work_uom", models.CharField(max_length=24)),
                ("snapshot_work_uom_ratio", models.DecimalField(decimal_places=6, default=1, max_digits=12)),
                ("snapshot_wbs_qty", models.DecimalField(decimal_places=8, default=0, max_digits=18)),
                ("snapshot_wbs_uom", models.CharField(blank=True, max_length=24)),
                ("snapshot_wbs_uom_ratio", models.DecimalField(decimal_places=6, default=1, max_digits=12)),
                ("snapshot_converted_qty", models.DecimalField(decimal_places=6, default=0, max_digits=24)),
                ("snapshot_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("snapshot_lines", models.JSONField(blank=True, default=list)),
                ("subtotal", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="construction_upa_attachments", to="core.company")),
                ("cost_sheet_item", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="upa_attachments", to="gsshop_construction.constructioncostsheetitem")),
                ("upa", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="attachments", to="gsshop_construction.constructionupa")),
            ],
            options={
                "ordering": ["cost_sheet_item", "id"],
                "constraints": [models.UniqueConstraint(fields=("upa", "cost_sheet_item"), name="unique_construction_upa_cost_sheet_item")],
            },
        ),
        migrations.CreateModel(
            name="ConstructionCostSheetAttachment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=255)),
                ("file", models.FileField(upload_to="construction/cost-sheet-attachments/")),
                ("file_size", models.PositiveIntegerField(default=0)),
                ("mime_type", models.CharField(blank=True, max_length=120)),
                ("uploaded_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("cost_sheet", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="attachments", to="gsshop_construction.constructioncostsheet")),
                ("cost_sheet_item", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="cost_sheet_attachments", to="gsshop_construction.constructioncostsheetitem")),
                ("cost_sheet_resource", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="cost_sheet_attachments", to="gsshop_construction.constructioncostsheetresource")),
                ("uploaded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="construction_cost_sheet_attachments", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at", "id"]},
        ),
        migrations.AddField(
            model_name="constructioncostsheetresource",
            name="upa_attachment",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="generated_resources", to="gsshop_construction.constructionupaattachment"),
        ),
        migrations.AddField(
            model_name="constructioncostsheetresource",
            name="upa_line_ref",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="generated_cost_sheet_resources", to="gsshop_construction.constructionupaline"),
        ),
        migrations.AddField(
            model_name="constructioncostsheetresource",
            name="pm_type",
            field=models.CharField(blank=True, choices=PM_TYPE_CHOICES, max_length=20, null=True),
        ),
        migrations.AddField(
            model_name="constructioncostsheetresource",
            name="shift_master",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="construction_cost_sheet_resources", to="gsshop_hr.shift"),
        ),
        migrations.AddField(
            model_name="constructioncostsheetresource",
            name="effective_days",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="constructioncostsheetresource",
            name="planned_manpower",
            field=models.PositiveIntegerField(default=1),
        ),
        migrations.AddField(
            model_name="constructioncostsheetresource",
            name="labour_hours_per_day",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5),
        ),
        migrations.AlterField(
            model_name="constructionboqtemplatecostline",
            name="input_type",
            field=models.CharField(choices=[("detailed", "Detailed"), ("lump_sum", "Lump Sum"), ("product", "Product"), ("manual", "Manual")], default="product", max_length=16),
        ),
        migrations.AlterField(
            model_name="constructionboqcostline",
            name="input_type",
            field=models.CharField(choices=[("detailed", "Detailed"), ("lump_sum", "Lump Sum"), ("product", "Product"), ("manual", "Manual")], default="product", max_length=16),
        ),
        migrations.AlterField(
            model_name="constructioncostsheetresource",
            name="input_type",
            field=models.CharField(choices=[("detailed", "Detailed"), ("lump_sum", "Lump Sum"), ("product", "Product"), ("manual", "Manual")], default="product", max_length=16),
        ),
        migrations.AlterField(
            model_name="constructionupaline",
            name="input_type",
            field=models.CharField(choices=[("detailed", "Detailed"), ("lump_sum", "Lump Sum"), ("product", "Product"), ("manual", "Manual")], default="product", max_length=16),
        ),
    ]
