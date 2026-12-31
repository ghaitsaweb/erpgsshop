# Generated manually for HMX Cost Sheet -> Job Order generation receipts.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_construction", "0010_quantity_survey_review_audit"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ConstructionGenerateJobOrderReceipt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("batch_key", models.CharField(max_length=255, unique=True)),
                ("payload_digest", models.CharField(max_length=64)),
                ("created_job_order_ids", models.JSONField(blank=True, default=list)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="construction_job_order_generation_receipts", to=settings.AUTH_USER_MODEL)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="construction_job_order_generation_receipts_by_company", to="core.company")),
                ("cost_sheet", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="job_order_generation_receipts", to="gsshop_construction.constructioncostsheet")),
                ("project", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="job_order_generation_receipts", to="gsshop_operations.constructionproject")),
            ],
            options={"ordering": ["-created_at", "id"]},
        ),
    ]
