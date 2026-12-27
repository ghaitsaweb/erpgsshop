import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0071_recruitment_interview_scorecards"),
    ]

    operations = [
        migrations.CreateModel(
            name="CandidateBlacklistEntry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reason", models.TextField()),
                ("blacklisted_until", models.DateField(blank=True, null=True)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("active", "Active"), ("removed", "Removed")], default="draft", max_length=16)),
                ("removed_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("removal_reason", models.TextField(blank=True)),
                ("candidate", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="blacklist_entries", to="gsshop_hr.candidate")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="candidate_blacklist_entries", to="core.company")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="created_candidate_blacklist_entries", to=settings.AUTH_USER_MODEL)),
                ("removed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="removed_candidate_blacklist_entries", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="candidateblacklistentry",
            constraint=models.UniqueConstraint(condition=models.Q(status="active"), fields=("company", "candidate"), name="unique_active_candidate_blacklist"),
        ),
        migrations.AddIndex(
            model_name="candidateblacklistentry",
            index=models.Index(fields=["company", "status", "blacklisted_until"], name="hr_candidate_blacklist_idx"),
        ),
    ]
