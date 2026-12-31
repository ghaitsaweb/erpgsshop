# Generated manually for payment-method-specific POS promotions.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_pos", "0009_loyalty_expiry_controls"),
    ]

    operations = [
        migrations.AddField(
            model_name="pospromotioncriterion",
            name="payment_method",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="promotion_criteria", to="gsshop_pos.pospaymentmethod"),
        ),
    ]
