from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gsshop_inventory", "0013_inventory_parity_completion")]

    operations = [
        migrations.AddField(
            model_name="inventorytransfer",
            name="approval_status",
            field=models.CharField(
                choices=[
                    ("approved", "Approved"),
                    ("pending", "Pending Approval"),
                    ("rejected", "Rejected"),
                ],
                db_index=True,
                default="approved",
                max_length=16,
            ),
        ),
    ]
