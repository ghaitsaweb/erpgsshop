# Generated manually for offline POS order idempotency.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_pos", "0006_posreturnline"),
    ]

    operations = [
        migrations.AddField(
            model_name="posorder",
            name="client_request_id",
            field=models.CharField(blank=True, max_length=64, null=True, unique=True),
        ),
    ]
