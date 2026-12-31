# Generated manually for HMX Quantity Survey source review parity.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_construction", "0009_labour_cost_rate_and_upa"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ConstructionQuantitySurveyJOSourceEvidence",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=255)),
                ("image", models.ImageField(blank=True, null=True, upload_to="construction/qs-review-evidence/")),
                ("file_size", models.PositiveIntegerField(default=0)),
                ("mime_type", models.CharField(blank=True, max_length=64)),
                ("uploaded_at", models.DateTimeField(blank=True, null=True)),
                ("is_draft_active", models.BooleanField(default=False)),
                ("source", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="review_evidence", to="gsshop_construction.constructionquantitysurveyjosource")),
                ("uploaded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="construction_qs_review_evidence", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["source", "id"]},
        ),
        migrations.CreateModel(
            name="ConstructionQuantitySurveyJOSourceReview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=1)),
                ("decision", models.CharField(choices=[("approved", "Approved"), ("rejected", "Rejected")], max_length=20)),
                ("available_quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("approved_quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("rejected_quantity", models.DecimalField(decimal_places=3, default=0, max_digits=18)),
                ("reason", models.TextField(blank=True)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("reviewer", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="construction_qs_source_reviews", to=settings.AUTH_USER_MODEL)),
                ("source", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="review_revisions", to="gsshop_construction.constructionquantitysurveyjosource")),
                ("evidence", models.ManyToManyField(blank=True, related_name="review_revisions", to="gsshop_construction.constructionquantitysurveyjosourceevidence")),
            ],
            options={
                "ordering": ["source", "-sequence"],
                "constraints": [models.UniqueConstraint(fields=("source", "sequence"), name="unique_construction_qs_source_review_sequence")],
            },
        ),
    ]
