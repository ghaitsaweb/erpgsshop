import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_purchase", "0064_purchase_budget_ledger"),
    ]

    operations = [
        migrations.AlterField(
            model_name="productbudgetmovement",
            name="movement_type",
            field=models.CharField(
                choices=[
                    ("reserve", "Reserve"),
                    ("release", "Release"),
                    ("consume", "Consume"),
                    ("commit", "Commit"),
                    ("reverse", "Reverse Consume"),
                    ("adjust", "Adjustment"),
                ],
                max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name="purchaseorderlinepricingprovenance",
            name="purchase_request_line",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="purchase_order_budget_provenance",
                to="gsshop_purchase.purchaserequestline",
            ),
        ),
    ]
