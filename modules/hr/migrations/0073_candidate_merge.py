import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0072_candidate_blacklist"),
    ]

    operations = [
        migrations.AddField(
            model_name="candidate",
            name="active",
            field=models.BooleanField(default=True, editable=False),
        ),
        migrations.AddField(
            model_name="candidate",
            name="merge_reason",
            field=models.TextField(blank=True, editable=False),
        ),
        migrations.AddField(
            model_name="candidate",
            name="merged_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="candidate",
            name="merged_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="merged_candidate_profiles",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="candidate",
            name="merged_into",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="merged_candidates",
                to="gsshop_hr.candidate",
            ),
        ),
        migrations.AddIndex(
            model_name="candidate",
            index=models.Index(fields=["company", "active"], name="hr_candidate_active_idx"),
        ),
        migrations.CreateModel(
            name="CandidateMergeAudit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("merged_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("reason", models.TextField()),
                ("moved_application_count", models.PositiveIntegerField(default=0)),
                ("moved_blacklist_count", models.PositiveIntegerField(default=0)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="candidate_merge_audits",
                        to="core.company",
                    ),
                ),
                (
                    "merged_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="candidate_merge_audits",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "primary_candidate",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="primary_candidate_merges",
                        to="gsshop_hr.candidate",
                    ),
                ),
                (
                    "secondary_candidate",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="secondary_candidate_merges",
                        to="gsshop_hr.candidate",
                    ),
                ),
            ],
            options={"ordering": ["-merged_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="candidatemergeaudit",
            constraint=models.UniqueConstraint(
                fields=("secondary_candidate",),
                name="unique_candidate_merge_secondary",
            ),
        ),
        migrations.AddIndex(
            model_name="candidatemergeaudit",
            index=models.Index(fields=["company", "merged_at"], name="hr_candidate_merge_idx"),
        ),
    ]
