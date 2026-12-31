from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0089_payrolldisbursement_settlement_sync_error_leaveencashment_disbursed"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrolldisbursement",
            name="account_snapshot",
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
        migrations.AddField(
            model_name="payrolldisbursement",
            name="posted_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
