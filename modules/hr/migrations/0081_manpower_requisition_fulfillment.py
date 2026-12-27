import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0080_link_requisition_to_manpower_plan"),
    ]

    operations = [
        migrations.AddField(
            model_name="manpowerrequisition",
            name="fulfilled_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="manpowerrequisition",
            name="fulfilled_by",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="fulfilled_manpower_requisitions",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="manpowerrequisition",
            name="fulfilled_headcount",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.CreateModel(
            name="ManpowerRequisitionFulfillment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("fulfilled_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("note", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_requisition_fulfillments", to="core.company")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="manpower_requisition_fulfillments", to="core.employee")),
                ("fulfilled_by", models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="manpower_requisition_fulfillment_actions", to=settings.AUTH_USER_MODEL)),
                ("requisition", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="fulfillments", to="gsshop_hr.manpowerrequisition")),
            ],
            options={"ordering": ["-fulfilled_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="manpowerrequisitionfulfillment",
            constraint=models.UniqueConstraint(fields=("requisition", "employee"), name="unique_manpower_requisition_employee"),
        ),
        migrations.AddIndex(
            model_name="manpowerrequisitionfulfillment",
            index=models.Index(fields=["company", "requisition", "fulfilled_at"], name="hr_manpower_fulfillment_idx"),
        ),
    ]
