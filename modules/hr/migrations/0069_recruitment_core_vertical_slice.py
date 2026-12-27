import uuid

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0068_live_tracking_vertical_slice"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecruitmentApplication",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reference", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("applied_date", models.DateField(default=django.utils.timezone.localdate)),
                ("source", models.CharField(blank=True, default="other", max_length=20)),
                ("score", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("screening_notes", models.TextField(blank=True)),
                ("expected_salary", models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                ("status", models.CharField(choices=[("applied", "Applied"), ("screening", "Screening"), ("interview", "Interview"), ("offer", "Offer"), ("hired", "Hired"), ("rejected", "Rejected"), ("withdrawn", "Withdrawn")], default="applied", max_length=16)),
                ("candidate", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="applications", to="gsshop_hr.candidate")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_applications", to="core.company")),
                ("job_position", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_applications", to="gsshop_hr.jobposition")),
                ("recruiter", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="recruitment_applications", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-applied_date", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentapplication",
            constraint=models.UniqueConstraint(condition=models.Q(status__in=["applied", "screening", "interview", "offer"]), fields=("candidate", "job_position"), name="unique_active_recruitment_application"),
        ),
        migrations.AddIndex(
            model_name="recruitmentapplication",
            index=models.Index(fields=["company", "status", "applied_date"], name="hr_recruit_app_status_idx"),
        ),
        migrations.AddIndex(
            model_name="recruitmentapplication",
            index=models.Index(fields=["job_position", "status"], name="hr_recruit_app_job_idx"),
        ),
        migrations.CreateModel(
            name="RecruitmentInterview",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("interview_type", models.CharField(choices=[("screening", "Screening"), ("technical", "Technical"), ("panel", "Panel"), ("hr", "HR"), ("final", "Final"), ("other", "Other")], default="screening", max_length=20)),
                ("meeting_method", models.CharField(choices=[("online", "Online"), ("in_person", "In Person"), ("phone", "Phone")], default="online", max_length=20)),
                ("scheduled_start", models.DateTimeField()),
                ("scheduled_end", models.DateTimeField()),
                ("status", models.CharField(choices=[("scheduled", "Scheduled"), ("completed", "Completed"), ("cancelled", "Cancelled")], default="scheduled", max_length=16)),
                ("score", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("feedback", models.TextField(blank=True)),
                ("cancellation_reason", models.TextField(blank=True)),
                ("application", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="interviews", to="gsshop_hr.recruitmentapplication")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_interviews", to="core.company")),
                ("interviewer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_interviews", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-scheduled_start", "-pk"]},
        ),
        migrations.AddIndex(
            model_name="recruitmentinterview",
            index=models.Index(fields=["company", "status", "scheduled_start"], name="hr_recruit_int_status_idx"),
        ),
        migrations.AddIndex(
            model_name="recruitmentinterview",
            index=models.Index(fields=["interviewer", "status", "scheduled_start"], name="hr_recruit_int_owner_idx"),
        ),
        migrations.CreateModel(
            name="RecruitmentOffer",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("offer_number", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("offered_salary", models.DecimalField(decimal_places=2, max_digits=18)),
                ("currency", models.CharField(default="IDR", max_length=3)),
                ("pay_frequency", models.CharField(default="monthly", max_length=12)),
                ("offer_date", models.DateField(default=django.utils.timezone.localdate)),
                ("expires_on", models.DateField(blank=True, null=True)),
                ("proposed_start_date", models.DateField(blank=True, null=True)),
                ("terms", models.TextField(blank=True)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("sent", "Sent"), ("accepted", "Accepted"), ("rejected", "Rejected"), ("cancelled", "Cancelled")], default="draft", max_length=16)),
                ("sent_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("accepted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("rejection_reason", models.TextField(blank=True)),
                ("application", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="offer", to="gsshop_hr.recruitmentapplication")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_offers", to="core.company")),
            ],
            options={"ordering": ["-offer_date", "-pk"]},
        ),
        migrations.AddIndex(
            model_name="recruitmentoffer",
            index=models.Index(fields=["company", "status", "offer_date"], name="hr_recruit_offer_status_idx"),
        ),
    ]
