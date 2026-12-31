from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_master_sale", "0012_commission_source_idempotency")]

    operations = [
        migrations.AlterField(
            model_name="salescommissionentry",
            name="status",
            field=models.CharField(choices=[("draft", "Draft"), ("approved", "Approved"), ("paid", "Paid"), ("reversed", "Reversed")], default="draft", max_length=12),
        ),
    ]
