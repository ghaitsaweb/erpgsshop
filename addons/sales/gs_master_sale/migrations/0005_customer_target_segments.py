from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_master_sale", "0004_sales_targeting_and_rewards"),
    ]

    operations = [
        migrations.AddField(
            model_name="salescustomertarget",
            name="customer_segments",
            field=models.ManyToManyField(blank=True, related_name="sales_customer_targets", to="gs_master_sale.salescustomersegment"),
        ),
        migrations.AddField(
            model_name="salescustomertarget",
            name="product_categories",
            field=models.ManyToManyField(blank=True, related_name="sales_customer_targets", to="gs_master_sale.salesproductcategory"),
        ),
    ]
