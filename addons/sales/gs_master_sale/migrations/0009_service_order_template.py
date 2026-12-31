from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_master_sale", "0008_hmx_service_order_statuses"),
    ]

    operations = [
        migrations.AddField(
            model_name="salesserviceorder",
            name="template",
            field=models.CharField(blank=True, max_length=120),
        ),
    ]
