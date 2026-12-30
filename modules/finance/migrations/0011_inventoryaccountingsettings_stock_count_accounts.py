import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_finance", "0010_expenseclaim_payroll_payslip_line_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventoryaccountingsettings",
            name="stock_count_gain_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_stock_count_gain_settings",
                to="gsshop_finance.account",
            ),
        ),
        migrations.AddField(
            model_name="inventoryaccountingsettings",
            name="stock_count_loss_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_stock_count_loss_settings",
                to="gsshop_finance.account",
            ),
        ),
        migrations.AddField(
            model_name="inventoryaccountingsettings",
            name="stock_count_revaluation_gain_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_stock_count_revaluation_gain_settings",
                to="gsshop_finance.account",
            ),
        ),
        migrations.AddField(
            model_name="inventoryaccountingsettings",
            name="stock_count_revaluation_loss_account",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_stock_count_revaluation_loss_settings",
                to="gsshop_finance.account",
            ),
        ),
    ]
