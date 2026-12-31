from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("erpshop_moduleai_assistant", "0019_ai_baileys_qr_wizard")]

    operations = [
        migrations.CreateModel(
            name="AIWorkEpisodeInteractionSignal",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("event_id", models.CharField(db_index=True, max_length=160, unique=True)),
                ("database_alias", models.CharField(blank=True, db_index=True, max_length=255)),
                ("actor_user_key", models.CharField(blank=True, db_index=True, max_length=64)),
                ("model_key", models.CharField(blank=True, db_index=True, max_length=128)),
                ("record_scope_token", models.CharField(blank=True, db_index=True, max_length=255)),
                ("workflow_scope", models.CharField(blank=True, db_index=True, max_length=128)),
                ("semantic_bucket", models.CharField(blank=True, db_index=True, max_length=64)),
                ("semantic_confidence", models.FloatField(default=0)),
                ("evidence_strength", models.CharField(blank=True, max_length=32)),
                ("occurred_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("link_status", models.CharField(db_index=True, default="linked", max_length=32)),
                ("link_confidence", models.FloatField(default=1.0)),
                ("link_reason", models.CharField(blank=True, max_length=128)),
                ("payload", models.JSONField(blank=True, default=dict)),
                ("episode", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="interaction_signal_links", to="erpshop_moduleai_assistant.aiworkepisode")),
                ("interaction_signal", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="episode_link", to="erpshop_moduleai_assistant.aihashyinteractionsignaloutbox")),
            ],
            options={"ordering": ["-occurred_at", "-created_at"]},
        ),
    ]
