import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0019_company_logo"),
        ("gsshop_hr", "0059_leave_request_reservation_cycles"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="LeaveAllocationRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("reference", models.CharField(blank=True, max_length=80, unique=True)),
                ("request_type", models.CharField(choices=[("by_date", "By Date"), ("by_overtime", "By Overtime")], default="by_date", max_length=20)),
                ("reason", models.TextField(blank=True)),
                ("start_date", models.DateField(blank=True, null=True)),
                ("end_date", models.DateField(blank=True, null=True)),
                ("half_day", models.BooleanField(default=False)),
                ("days", models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=7)),
                ("attachment_name", models.CharField(blank=True, max_length=255)),
                ("attachment_content_type", models.CharField(blank=True, max_length=120)),
                ("attachment_content", models.BinaryField(blank=True, editable=False, null=True)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("submitted", "To Approve"), ("approved", "Approved"), ("rejected", "Refused"), ("cancelled", "Cancelled")], default="draft", max_length=16)),
                ("submitted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("decided_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("decision_note", models.TextField(blank=True)),
                ("approver", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="leave_allocation_request_approvals", to=settings.AUTH_USER_MODEL)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="leave_allocation_requests", to="core.company")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="leave_allocation_requests", to="core.employee")),
                ("leave_type", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="additional_allocation_requests", to="gsshop_hr.leavetype")),
                ("overtime_request", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="leave_allocation_requests", to="gsshop_hr.overtimerequest")),
                ("requested_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="leave_allocation_requests", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["-created_at", "-pk"],
                "indexes": [models.Index(fields=["employee", "status", "created_at"], name="hr_leave_alloc_req_idx")],
            },
        ),
        migrations.AddField(
            model_name="leavetype",
            name="allow_additional_request_from_employee",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="leavebucket",
            name="allocation_request",
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="bucket", to="gsshop_hr.leaveallocationrequest"),
        ),
        migrations.AddField(
            model_name="leavemovement",
            name="allocation_request",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="movements", to="gsshop_hr.leaveallocationrequest"),
        ),
        migrations.AddConstraint(
            model_name="leavemovement",
            constraint=models.UniqueConstraint(condition=models.Q(allocation_request__isnull=False), fields=("allocation_request",), name="unique_leave_allocation_request_movement"),
        ),
    ]
