# Generated manually for loyalty point expiry controls.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_pos", "0008_posomnichannelproductmapping"),
    ]

    operations = [
        migrations.AddField(
            model_name="loyaltyprogram",
            name="point_expiry_days",
            field=models.PositiveIntegerField(default=0, help_text="0 means loyalty points never expire."),
        ),
        migrations.AddField(
            model_name="loyaltytransaction",
            name="expires_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
