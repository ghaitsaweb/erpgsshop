import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("gsshop_inventory", "0018_inventorystockfinanceledger"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorystockcount",
            name="accounting_status",
            field=models.CharField(
                choices=[
                    ("not_required", "No Cost Revaluation"),
                    ("pending_approval", "Cost Revaluation Pending Approval"),
                    ("approved", "Cost Revaluation Approved"),
                    ("posted", "Cost Revaluation Posted"),
                    ("reversed", "Cost Revaluation Reversed"),
                ],
                db_index=True,
                default="not_required",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="inventorystockcount",
            name="accounting_approved_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="inventorystockcount",
            name="accounting_approved_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="approved_inventory_stock_count_accounting",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="inventorystockcount",
            name="accounting_reversed_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="inventorystockcount",
            name="accounting_reversed_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="reversed_inventory_stock_count_accounting",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddIndex(
            model_name="inventorystockcount",
            index=models.Index(
                fields=["company", "warehouse", "accounting_status"],
                name="inventory_count_acct_idx",
            ),
        ),
    ]
