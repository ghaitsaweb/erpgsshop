import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0082_recruitment_application_employee_handoff"),
    ]

    operations = [
        migrations.AddField(
            model_name="recruitmentinterview",
            name="schedule_version",
            field=models.PositiveIntegerField(default=1, editable=False),
        ),
        migrations.CreateModel(
            name="RecruitmentInterviewHistory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("event_type", models.CharField(choices=[("rescheduled", "Rescheduled"), ("cancelled", "Cancelled")], max_length=16)),
                ("old_start", models.DateTimeField(blank=True, null=True)),
                ("old_end", models.DateTimeField(blank=True, null=True)),
                ("new_start", models.DateTimeField(blank=True, null=True)),
                ("new_end", models.DateTimeField(blank=True, null=True)),
                ("reason", models.TextField(blank=True)),
                ("changed_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("changed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="recruitment_interview_history_actions", to=settings.AUTH_USER_MODEL)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_interview_histories", to="core.company")),
                ("interview", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="schedule_history", to="gsshop_hr.recruitmentinterview")),
            ],
            options={
                "ordering": ["-changed_at", "-pk"],
            },
        ),
        migrations.AddIndex(
            model_name="recruitmentinterviewhistory",
            index=models.Index(fields=["company", "interview", "changed_at"], name="hr_recruit_int_hist_idx"),
        ),
    ]
