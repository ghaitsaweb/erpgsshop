from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_master_sale", "0009_service_order_template"),
    ]

    operations = [
        migrations.AddField(model_name="salesteam", name="code", field=models.CharField(blank=True, max_length=40)),
        migrations.AddField(model_name="salesteam", name="role", field=models.CharField(default="Sales", max_length=80)),
        migrations.AddField(model_name="salesteam", name="access_group", field=models.CharField(blank=True, max_length=120)),
        migrations.AddField(model_name="salesteam", name="product_categories", field=models.ManyToManyField(blank=True, related_name="sales_teams", to="gs_master_sale.salesproductcategory")),
        migrations.AddField(model_name="salesteam", name="customer_segments", field=models.ManyToManyField(blank=True, related_name="sales_teams", to="gs_master_sale.salescustomersegment")),
        migrations.AddField(model_name="salesteammember", name="product_categories", field=models.ManyToManyField(blank=True, related_name="sales_team_members", to="gs_master_sale.salesproductcategory")),
    ]
