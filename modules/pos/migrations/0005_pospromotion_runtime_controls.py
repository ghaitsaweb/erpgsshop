# Generated manually for the POS terminal promotion runtime controls.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_pos", "0004_posorder_preorder_and_return_lifecycle"),
    ]

    operations = [
        migrations.AddField(
            model_name="pospromotion",
            name="priority",
            field=models.PositiveIntegerField(default=10),
        ),
        migrations.AddField(
            model_name="pospromotion",
            name="stackable",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="pospromotion",
            name="usage_limit",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="pospromotion",
            name="usage_limit_per_customer",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
