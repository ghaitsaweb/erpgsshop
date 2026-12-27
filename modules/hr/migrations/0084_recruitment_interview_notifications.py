import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0083_recruitment_interview_schedule_history"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecruitmentInterviewNotification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("event_type", models.CharField(choices=[("scheduled", "Scheduled"), ("rescheduled", "Rescheduled"), ("cancelled", "Cancelled"), ("reminder", "Reminder")], max_length=16)),
                ("recipient_type", models.CharField(choices=[("candidate", "Candidate"), ("interviewer", "Interviewer"), ("recruiter", "Recruiter / Owner")], max_length=16)),
                ("recipient_email", models.EmailField(blank=True, max_length=254)),
                ("subject", models.CharField(max_length=255)),
                ("body", models.TextField()),
                ("scheduled_for", models.DateTimeField(default=django.utils.timezone.now)),
                ("sent_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("sent", "Sent"), ("failed", "Failed"), ("skipped", "Skipped")], default="pending", max_length=16)),
                ("attempt_count", models.PositiveIntegerField(default=0, editable=False)),
                ("last_error", models.TextField(blank=True, editable=False)),
                ("schedule_version", models.PositiveIntegerField(default=1)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_interview_notifications", to="core.company")),
                ("interview", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="notifications", to="gsshop_hr.recruitmentinterview")),
            ],
            options={"ordering": ["scheduled_for", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentinterviewnotification",
            constraint=models.UniqueConstraint(
                fields=("interview", "event_type", "recipient_type", "recipient_email", "schedule_version"),
                name="unique_recruitment_interview_notification",
            ),
        ),
        migrations.AddIndex(
            model_name="recruitmentinterviewnotification",
            index=models.Index(fields=["company", "status", "scheduled_for"], name="hr_recruit_int_notif_idx"),
        ),
        migrations.AddIndex(
            model_name="recruitmentinterviewnotification",
            index=models.Index(fields=["interview", "event_type", "schedule_version"], name="hr_recruit_int_notif_key_idx"),
        ),
    ]
