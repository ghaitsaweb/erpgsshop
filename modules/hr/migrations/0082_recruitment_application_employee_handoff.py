import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0081_manpower_requisition_fulfillment"),
    ]

    operations = [
        migrations.AddField(
            model_name="recruitmentapplication",
            name="employee",
            field=models.ForeignKey(
                blank=True,
                null=True,
                editable=False,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="recruitment_application_handoffs",
                to="core.employee",
            ),
        ),
        migrations.AddField(
            model_name="recruitmentapplication",
            name="employee_handoff",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name="recruitmentapplication",
            name="employee_handoff_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="recruitmentapplication",
            name="employee_handoff_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                editable=False,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="recruitment_application_handoff_actions",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="recruitmentapplication",
            name="employee_handoff_note",
            field=models.TextField(blank=True, editable=False),
        ),
        migrations.AddConstraint(
            model_name="recruitmentapplication",
            constraint=models.UniqueConstraint(
                condition=models.Q(("employee__isnull", False)),
                fields=("employee",),
                name="unique_recruitment_handoff_employee",
            ),
        ),
    ]
