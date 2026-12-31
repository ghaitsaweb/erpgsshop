from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gs_hr_accounting", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrolldisbursementliabilityline",
            name="source_snapshot",
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
        migrations.AddField(
            model_name="payrolldisbursementdetail",
            name="internal_note",
            field=models.TextField(blank=True),
        ),
    ]
