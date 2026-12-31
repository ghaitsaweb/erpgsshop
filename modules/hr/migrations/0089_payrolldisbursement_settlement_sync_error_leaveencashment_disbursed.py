from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0088_payrolldisbursement_confirmed_by"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrolldisbursement",
            name="settlement_sync_error",
            field=models.TextField(blank=True, editable=False),
        ),
        migrations.AlterField(
            model_name="leaveencashment",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("submitted", "To Approve"),
                    ("approved", "Approved"),
                    ("waiting_for_payroll", "Waiting for Payroll"),
                    ("payroll_generated", "Payroll Generated"),
                    ("disbursed", "Disbursed"),
                    ("rejected", "Refused"),
                    ("cancelled", "Cancelled"),
                ],
                default="draft",
                max_length=24,
            ),
        ),
    ]
