import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0074_recruitment_offer_letters"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecruitmentInterviewerAvailability",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("weekday", models.PositiveSmallIntegerField(blank=True, help_text="Monday=0 through Sunday=6", null=True)),
                ("start_time", models.TimeField()),
                ("end_time", models.TimeField()),
                ("timezone_name", models.CharField(default="Asia/Jakarta", max_length=64)),
                ("status", models.CharField(choices=[("active", "Active"), ("inactive", "Inactive")], default="active", max_length=12)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="recruitment_interviewer_availability",
                        to="core.company",
                    ),
                ),
                (
                    "interviewer",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="recruitment_interviewer_availability",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ["interviewer", "weekday", "start_time", "pk"]},
        ),
        migrations.AddIndex(
            model_name="recruitmentintervieweravailability",
            index=models.Index(fields=["company", "interviewer", "status", "weekday"], name="hr_interviewer_avail_idx"),
        ),
    ]
