import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_finance", "0013_inventorywarehouseaccountingrule"),
        ("organization", "0002_recordorganizationscope"),
    ]

    operations = [
        migrations.AddField(
            model_name="journalentry",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="journal_entries",
                to="organization.branch",
            ),
        ),
    ]
