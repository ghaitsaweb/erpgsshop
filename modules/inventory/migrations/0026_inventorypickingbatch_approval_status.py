from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gsshop_inventory", "0025_inventorypickingscanmove")]

    operations = [
        migrations.AddField(
            model_name="inventorypickingbatch",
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
