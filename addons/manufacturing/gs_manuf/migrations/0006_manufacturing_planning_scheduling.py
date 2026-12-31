import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_operations", "0005_manufacturing_output_history"),
    ]

    operations = [
        migrations.CreateModel(
            name="ManufacturingWorkCenterGroup",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("name", models.CharField(max_length=160)),
                ("active", models.BooleanField(default=True)),
                ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_work_center_groups", to="core.company")),
                ("work_centers", models.ManyToManyField(blank=True, related_name="groups", to="gsshop_operations.manufacturingworkcenter")),
            ],
            options={"ordering": ["code"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingworkcentergroup",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_mfg_workcenter_group_code"),
        ),
        migrations.CreateModel(
            name="ManufacturingLabor",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=40)),
                ("name", models.CharField(max_length=160)),
                ("hourly_cost", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("active", models.BooleanField(default=True)),
                ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_labor", to="core.company")),
                ("employee", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manufacturing_labor_profiles", to="core.employee")),
                ("work_center", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="labor_profiles", to="gsshop_operations.manufacturingworkcenter")),
            ],
            options={"ordering": ["code"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturinglabor",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_mfg_labor_code"),
        ),
        migrations.AddConstraint(
            model_name="manufacturinglabor",
            constraint=models.CheckConstraint(condition=models.Q(hourly_cost__gte=0), name="mfg_labor_cost_nonnegative"),
        ),
        migrations.CreateModel(
            name="ManufacturingWorkCenterSchedule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("planned_start", models.DateTimeField()),
                ("planned_end", models.DateTimeField()),
                ("actual_start", models.DateTimeField(blank=True, null=True)),
                ("actual_end", models.DateTimeField(blank=True, null=True)),
                ("status", models.CharField(choices=[("planned", "Planned"), ("confirmed", "Confirmed"), ("in_progress", "In Progress"), ("done", "Done"), ("cancelled", "Cancelled")], db_index=True, default="planned", max_length=16)),
                ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_work_center_schedules", to="core.company")),
                ("job_order", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="work_center_schedules", to="gsshop_operations.manufacturingjoborder")),
                ("work_center", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="schedules", to="gsshop_operations.manufacturingworkcenter")),
            ],
            options={"ordering": ["planned_start", "pk"]},
        ),
        migrations.CreateModel(
            name="ManufacturingPlan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("number", models.CharField(max_length=40)),
                ("horizon_start", models.DateField()),
                ("horizon_end", models.DateField()),
                ("status", models.CharField(choices=[("draft", "Draft"), ("running", "Running"), ("done", "Done"), ("cancelled", "Cancelled")], db_index=True, default="draft", max_length=16)),
                ("generated_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_plans", to="core.company")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_plans", to="core.warehouse")),
            ],
            options={"ordering": ["-horizon_start", "-created_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingplan",
            constraint=models.UniqueConstraint(fields=("company", "number"), name="unique_mfg_plan_number"),
        ),
        migrations.CreateModel(
            name="ManufacturingPlanLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("due_date", models.DateField()),
                ("demand_quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("on_hand_quantity", models.DecimalField(decimal_places=3, default=0, editable=False, max_digits=18)),
                ("scheduled_quantity", models.DecimalField(decimal_places=3, default=0, editable=False, max_digits=18)),
                ("shortage_quantity", models.DecimalField(decimal_places=3, default=0, editable=False, max_digits=18)),
                ("suggested_quantity", models.DecimalField(decimal_places=3, default=0, editable=False, max_digits=18)),
                ("status", models.CharField(choices=[("covered", "Covered"), ("shortage", "Shortage"), ("planned", "Planned")], db_index=True, default="planned", max_length=16)),
                ("notes", models.TextField(blank=True)),
                ("bom", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_plan_lines", to="gsshop_operations.billofmaterial")),
                ("manufacturing_order", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="planning_lines", to="gsshop_operations.manufacturingorder")),
                ("plan", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gsshop_operations.manufacturingplan")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_plan_lines", to="core.product")),
            ],
            options={"ordering": ["due_date", "product__name", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingplanline",
            constraint=models.CheckConstraint(condition=models.Q(demand_quantity__gte=0), name="mfg_plan_demand_nonnegative"),
        ),
        migrations.CreateModel(
            name="ManufacturingMasterSchedule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("schedule_date", models.DateField()),
                ("planned_quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("produced_quantity", models.DecimalField(decimal_places=3, default=0, editable=False, max_digits=18)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("approved", "Approved"), ("closed", "Closed"), ("cancelled", "Cancelled")], db_index=True, default="draft", max_length=16)),
                ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_master_schedules", to="core.company")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_master_schedules", to="core.product")),
                ("warehouse", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_master_schedules", to="core.warehouse")),
            ],
            options={"ordering": ["schedule_date", "product__name", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingmasterschedule",
            constraint=models.UniqueConstraint(fields=("company", "product", "warehouse", "schedule_date"), name="unique_mfg_master_schedule_day"),
        ),
        migrations.AddConstraint(
            model_name="manufacturingmasterschedule",
            constraint=models.CheckConstraint(condition=models.Q(planned_quantity__gte=0), name="mfg_master_schedule_nonnegative"),
        ),
        migrations.CreateModel(
            name="ManufacturingCostActualization",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("number", models.CharField(max_length=40)),
                ("material_cost", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("labor_cost", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("overhead_cost", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("total_cost", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=18)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("posted", "Posted"), ("reversed", "Reversed")], db_index=True, default="draft", max_length=16)),
                ("posted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_cost_actualizations", to="core.company")),
                ("manufacturing_order", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="cost_actualization", to="gsshop_operations.manufacturingorder")),
                ("posted_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="posted_manufacturing_cost_actualizations", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingcostactualization",
            constraint=models.UniqueConstraint(fields=("company", "number"), name="unique_mfg_cost_actualization_number"),
        ),
        migrations.AddConstraint(
            model_name="manufacturingcostactualization",
            constraint=models.CheckConstraint(condition=models.Q(overhead_cost__gte=0), name="mfg_actualization_overhead_nonnegative"),
        ),
        migrations.CreateModel(
            name="ManufacturingJobOrderSplit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("number", models.CharField(max_length=40)),
                ("quantity", models.DecimalField(decimal_places=3, max_digits=18)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("posted", "Posted"), ("cancelled", "Cancelled")], db_index=True, default="draft", max_length=16)),
                ("notes", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manufacturing_job_order_splits", to="core.company")),
                ("resulting_job_order", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="split_from_documents", to="gsshop_operations.manufacturingjoborder")),
                ("source_job_order", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="splits", to="gsshop_operations.manufacturingjoborder")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="manufacturingjobordersplit",
            constraint=models.UniqueConstraint(fields=("company", "number"), name="unique_mfg_job_split_number"),
        ),
        migrations.AddConstraint(
            model_name="manufacturingjobordersplit",
            constraint=models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_job_split_quantity_positive"),
        ),
    ]

