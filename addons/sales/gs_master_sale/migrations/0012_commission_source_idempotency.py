from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gs_master_sale", "0011_hmx_sales_engines")]

    operations = [
        migrations.RemoveConstraint(
            model_name="salescommissionentry",
            name="gs_sale_commission_entry",
        ),
        migrations.AddConstraint(
            model_name="salescommissionentry",
            constraint=models.UniqueConstraint(
                fields=("source_type", "source_id", "salesperson", "plan"),
                name="gs_sale_commission_source",
            ),
        ),
    ]
