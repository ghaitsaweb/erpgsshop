# Generated manually for provider-neutral omnichannel catalog mapping.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_pos", "0007_posorder_client_request_id"),
    ]

    operations = [
        migrations.CreateModel(
            name="POSOmnichannelProductMapping",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("provider", models.CharField(max_length=40)),
                ("external_product_id", models.CharField(max_length=160)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="pos_omnichannel_product_mappings", to="core.company")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="pos_omnichannel_mappings", to="core.product")),
                ("profile", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="omnichannel_product_mappings", to="gsshop_pos.posprofile")),
            ],
            options={"ordering": ["provider", "external_product_id"]},
        ),
        migrations.AddConstraint(
            model_name="posomnichannelproductmapping",
            constraint=models.UniqueConstraint(fields=("profile", "provider", "external_product_id"), name="unique_pos_omnichannel_product_mapping"),
        ),
    ]
