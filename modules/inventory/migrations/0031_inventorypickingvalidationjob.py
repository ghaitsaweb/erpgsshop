import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("gsshop_inventory", "0030_inventorypickingbatch_delivery_type"),
    ]

    operations = [
        migrations.AlterField(
            model_name="inventorypickingbatch",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("confirmed", "Confirmed"),
                    ("ready", "Ready"),
                    ("validating", "Validating"),
                    ("done", "Done"),
                    ("failed", "Failed"),
                    ("cancelled", "Cancelled"),
                ],
                db_index=True,
                default="draft",
                max_length=16,
            ),
        ),
        migrations.CreateModel(
            name="InventoryPickingValidationJob",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("status", models.CharField(choices=[("queued", "Queued"), ("running", "Running"), ("done", "Done"), ("failed", "Failed"), ("cancelled", "Cancelled")], db_index=True, default="queued", max_length=16)),
                ("client_request_id", models.CharField(blank=True, db_index=True, max_length=128)),
                ("celery_task_id", models.CharField(blank=True, max_length=64, unique=True)),
                ("wizard_options", models.JSONField(blank=True, default=dict)),
                ("result", models.JSONField(blank=True, default=dict)),
                ("error_message", models.TextField(blank=True)),
                ("attempt_count", models.PositiveIntegerField(default=0)),
                ("requested_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("started_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("finished_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("batch", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="validation_jobs", to="gsshop_inventory.inventorypickingbatch")),
                ("requested_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="inventory_picking_validation_jobs", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["-created_at", "-pk"],
                "indexes": [models.Index(fields=["batch", "status", "created_at"], name="inv_pick_validation_job_idx")],
                "constraints": [
                    models.UniqueConstraint(condition=~models.Q(client_request_id=""), fields=("batch", "client_request_id"), name="unique_inventory_pick_validation_request"),
                ],
            },
        ),
    ]

