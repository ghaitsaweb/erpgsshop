import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0076_recruitment_availability_date_specific"),
    ]

    operations = [
        migrations.AddField(
            model_name="recruitmentapplication",
            name="disposition_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="recruitmentapplication",
            name="disposition_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="recruitment_application_dispositions",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="recruitmentapplication",
            name="disposition_reason",
            field=models.TextField(blank=True, editable=False),
        ),
        migrations.AddIndex(
            model_name="recruitmentapplication",
            index=models.Index(
                fields=["company", "disposition_at"],
                name="hr_recruit_app_disp_idx",
            ),
        ),
    ]
