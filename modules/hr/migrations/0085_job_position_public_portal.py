from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0084_recruitment_interview_notifications"),
    ]

    operations = [
        migrations.AddField(
            model_name="jobposition",
            name="portal_deadline",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="jobposition",
            name="portal_description",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="jobposition",
            name="portal_featured",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="jobposition",
            name="portal_published_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="jobposition",
            name="portal_slug",
            field=models.SlugField(blank=True, default="", max_length=140),
        ),
        migrations.AddField(
            model_name="jobposition",
            name="recruitment_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddConstraint(
            model_name="jobposition",
            constraint=models.UniqueConstraint(
                condition=~models.Q(("portal_slug", "")),
                fields=("company", "portal_slug"),
                name="unique_job_position_portal_slug_per_company",
            ),
        ),
        migrations.AddIndex(
            model_name="jobposition",
            index=models.Index(fields=["company", "active", "recruitment_enabled", "portal_published_at"], name="hr_job_portal_publish_idx"),
        ),
    ]
