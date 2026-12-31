from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0090_payrolldisbursement_audit_snapshot_posted_at"),
    ]

    operations = [
        migrations.AlterField(
            model_name="payrolldisbursement",
            name="payment_reference",
            field=models.CharField(blank=True, editable=False, max_length=255),
        ),
    ]
