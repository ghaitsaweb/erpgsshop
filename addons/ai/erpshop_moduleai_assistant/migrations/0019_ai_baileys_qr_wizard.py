from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("erpshop_moduleai_assistant", "0018_ai_baileys_sales")]

    operations = [
        migrations.CreateModel(
            name="AIBaileysWhatsAppQRWizard",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("session_key", models.CharField(blank=True, max_length=160)),
                ("qr_code_data_uri", models.TextField(blank=True)),
                ("pairing_instruction", models.TextField(blank=True)),
                ("login_status", models.CharField(default="qr_ready", max_length=32)),
                ("login_success", models.BooleanField(default=False)),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                ("sales_person", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="qr_wizards", to="erpshop_moduleai_assistant.aibaileyssalesperson")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="ai_baileys_qr_wizards", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
    ]
