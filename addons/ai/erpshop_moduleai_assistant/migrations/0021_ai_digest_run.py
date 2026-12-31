from django.db import migrations, models
import django.db.models.deletion
from django.utils import timezone
import uuid


class Migration(migrations.Migration):
    dependencies = [("erpshop_moduleai_assistant", "0020_ai_work_episode_interaction_signal")]

    operations = [
        migrations.CreateModel(
            name="AIDigestRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("run_key", models.CharField(db_index=True, default=uuid.uuid4, editable=False, max_length=128, unique=True)),
                ("rule_key", models.CharField(db_index=True, max_length=100)),
                ("detector_key", models.CharField(blank=True, db_index=True, max_length=255)),
                ("owner_module", models.CharField(blank=True, db_index=True, max_length=255)),
                ("trigger_type", models.CharField(max_length=20)),
                ("idempotency_key", models.CharField(db_index=True, max_length=255, unique=True)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("running", "Running"), ("completed", "Completed"), ("partial", "Partial"), ("failed", "Failed"), ("skipped", "Skipped")], db_index=True, default="pending", max_length=20)),
                ("scheduled_for", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("started_at", models.DateTimeField(db_index=True, default=timezone.now)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("result_count", models.IntegerField(default=0)),
                ("result_state", models.CharField(blank=True, max_length=32)),
                ("error_code", models.CharField(blank=True, max_length=64)),
                ("error_message", models.TextField(blank=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("rule", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="runs", to="erpshop_moduleai_assistant.aidigestrule")),
            ],
            options={"ordering": ["-started_at", "-pk"]},
        ),
    ]
