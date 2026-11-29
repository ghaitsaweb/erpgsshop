from datetime import timedelta

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.utils import timezone


def backfill_employee_document_parity(apps, schema_editor):
    EmployeeDocument = apps.get_model("gsshop_hr", "EmployeeDocument")
    EmployeeDocumentSequence = apps.get_model("gsshop_hr", "EmployeeDocumentSequence")
    counters = {}
    batch = []
    fields = [
        "company", "name", "document_code", "category", "department", "job_position",
        "active", "document_status", "compliance_status", "is_compliant",
        "expiry_window_start", "next_notification_date", "is_latest_version",
    ]
    today = timezone.localdate()
    queryset = (
        EmployeeDocument.objects.select_related("employee", "document_type")
        .defer("attachment_content")
        .order_by("company_id", "pk")
    )
    # scale-guard: allow SG003 — one-time additive migration streams and writes fixed 500-row batches.
    for document in queryset.iterator(chunk_size=500):
        company_id = document.employee.company_id
        number = counters.get(company_id, 0) + 1
        counters[company_id] = number
        created_date = timezone.localtime(document.created_at).date() if document.created_at else today
        document.company_id = company_id
        document.name = document.name or f"{document.employee.name} - {document.document_type.name}"
        document.document_code = document.document_code or (
            f"DOC/EMP/{created_date.year:04d}/{created_date.month:02d}/{number:03d}"
        )
        document.category = document.document_type.category
        document.department_id = getattr(document.employee, "department_record_id", None)
        document.job_position_id = getattr(document.employee, "job_position_id", None)
        document.active = document.status not in {"archived", "expired"}
        document.is_latest_version = document.status != "replaced" and not document.replaced_by_id
        notify_days = document.document_type.expiry_notification_days
        if document.expiry_date and notify_days:
            document.expiry_window_start = document.expiry_date - timedelta(days=notify_days)
            document.next_notification_date = document.expiry_window_start
        if document.status == "archived" or not document.active:
            document.document_status = "archived" if document.status == "archived" else "expired"
        elif document.status == "expired" or (document.expiry_date and document.expiry_date < today):
            document.document_status = "expired"
        elif document.expiry_date and notify_days is not None and (document.expiry_date - today).days <= notify_days:
            document.document_status = "expiring"
        else:
            document.document_status = "valid"
        if not document.document_type.mandatory:
            document.is_compliant = True
            document.compliance_status = "not_required"
        elif document.status == "active" and document.document_status in {"valid", "expiring"}:
            document.is_compliant = True
            document.compliance_status = "compliant"
        else:
            document.is_compliant = False
            document.compliance_status = "non_compliant"
        batch.append(document)
        if len(batch) == 500:
            EmployeeDocument.objects.bulk_update(batch, fields, batch_size=500)
            batch.clear()
    if batch:
        EmployeeDocument.objects.bulk_update(batch, fields, batch_size=500)
    EmployeeDocumentSequence.objects.bulk_create(
        [
            EmployeeDocumentSequence(company_id=company_id, next_number=next_number + 1)
            for company_id, next_number in counters.items()
        ],
        ignore_conflicts=True,
        batch_size=500,
    )


def normalize_bulk_upload_states(apps, schema_editor):
    BulkUpload = apps.get_model("gsshop_hr", "EmployeeDocumentBulkUpload")
    BulkUpload.objects.filter(status="processing").update(status="processed")
    BulkUpload.objects.filter(status="completed").update(status="done")
    BulkUpload.objects.filter(status__in=["partial", "failed"]).update(status="processed")


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0038_attendancecalculation_attendanceformularule_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="EmployeeDocumentSequence",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("next_number", models.PositiveBigIntegerField(default=1)),
            ],
        ),
        migrations.AddField(
            model_name="documenttype",
            name="category",
            field=models.CharField(blank=True, choices=[("identity", "Identity Document"), ("legal", "Legal Document"), ("tax", "Tax Document"), ("employment", "Employment Document"), ("medical", "Medical Document")], max_length=20),
        ),
        migrations.AddField(
            model_name="documenttype",
            name="expiry_notification_days",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="documenttype",
            name="notified_employees",
            field=models.ManyToManyField(blank=True, related_name="document_notification_types", to="core.employee"),
        ),
        migrations.AddField(model_name="documenttype", name="notify_employee", field=models.BooleanField(default=False)),
        migrations.AddField(
            model_name="documenttype",
            name="notify_frequency",
            field=models.CharField(blank=True, choices=[("weekly", "Weekly"), ("monthly", "Monthly")], max_length=12),
        ),
        migrations.AddField(model_name="documenttype", name="notify_manager", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="active", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="completed_at", field=models.DateTimeField(blank=True, editable=False, null=True)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="duplicate_count", field=models.PositiveIntegerField(default=0, editable=False)),
        migrations.AddField(
            model_name="employeedocumentbulkupload",
            name="employee",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="document_bulk_uploads", to="core.employee"),
        ),
        migrations.AddField(model_name="employeedocumentbulkupload", name="expiry_date", field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="imported_count", field=models.PositiveIntegerField(default=0, editable=False)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="invalid_count", field=models.PositiveIntegerField(default=0, editable=False)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="issue_date", field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="missing_count", field=models.PositiveIntegerField(default=0, editable=False)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="name", field=models.CharField(blank=True, max_length=100)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="notes", field=models.TextField(blank=True)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="ready_count", field=models.PositiveIntegerField(default=0, editable=False)),
        migrations.AddField(model_name="employeedocumentbulkupload", name="total_files", field=models.PositiveIntegerField(default=0, editable=False)),
        migrations.AlterField(
            model_name="employeedocumentbulkupload",
            name="document_type",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="bulk_uploads", to="gsshop_hr.documenttype"),
        ),
        migrations.AlterField(
            model_name="employeedocumentbulkupload",
            name="processed_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="employee_document_bulk_uploads", to=settings.AUTH_USER_MODEL),
        ),
        migrations.AlterField(model_name="employeedocumentbulkupload", name="source_file_url", field=models.URLField(blank=True)),
        migrations.RunPython(normalize_bulk_upload_states, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="employeedocumentbulkupload",
            name="status",
            field=models.CharField(choices=[("draft", "Draft"), ("processed", "Processed"), ("done", "Done")], default="draft", max_length=16),
        ),
        migrations.AddField(model_name="employeedocument", name="active", field=models.BooleanField(default=True)),
        migrations.AddField(model_name="employeedocument", name="attachment_checksum", field=models.CharField(blank=True, editable=False, max_length=64)),
        migrations.AddField(model_name="employeedocument", name="category", field=models.CharField(blank=True, editable=False, max_length=20)),
        migrations.AddField(
            model_name="employeedocument",
            name="company",
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="employee_documents", to="core.company"),
        ),
        migrations.AddField(
            model_name="employeedocument",
            name="compliance_status",
            field=models.CharField(choices=[("compliant", "Compliant"), ("non_compliant", "Non-Compliant"), ("not_required", "Not Required")], default="not_required", editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="employeedocument",
            name="department",
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="employee_documents", to="gsshop_hr.department"),
        ),
        migrations.AddField(model_name="employeedocument", name="document_code", field=models.CharField(blank=True, editable=False, max_length=50)),
        migrations.AddField(
            model_name="employeedocument",
            name="document_status",
            field=models.CharField(choices=[("valid", "Active & Valid"), ("expiring", "Expiring Soon"), ("expired", "Expired"), ("archived", "Archived")], default="valid", editable=False, max_length=16),
        ),
        migrations.AddField(model_name="employeedocument", name="expiry_window_start", field=models.DateField(blank=True, editable=False, null=True)),
        migrations.AddField(model_name="employeedocument", name="is_compliant", field=models.BooleanField(default=True, editable=False)),
        migrations.AddField(model_name="employeedocument", name="is_latest_version", field=models.BooleanField(default=True, editable=False)),
        migrations.AddField(
            model_name="employeedocument",
            name="job_position",
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="employee_documents", to="gsshop_hr.jobposition"),
        ),
        migrations.AddField(model_name="employeedocument", name="last_notification_date", field=models.DateField(blank=True, editable=False, null=True)),
        migrations.AddField(model_name="employeedocument", name="name", field=models.CharField(blank=True, max_length=255)),
        migrations.AddField(model_name="employeedocument", name="next_notification_date", field=models.DateField(blank=True, editable=False, null=True)),
        migrations.AlterField(
            model_name="employeedocument",
            name="status",
            field=models.CharField(choices=[("draft", "Draft"), ("active", "Active"), ("expired", "Expired"), ("replaced", "Replaced"), ("archived", "Archived")], default="active", max_length=16),
        ),
        migrations.AlterField(model_name="employeedocument", name="verified", field=models.BooleanField(default=True)),
        migrations.AddField(
            model_name="employeedocumentsequence",
            name="company",
            field=models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="employee_document_sequence", to="core.company"),
        ),
        migrations.RunPython(backfill_employee_document_parity, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="employeedocument",
            name="company",
            field=models.ForeignKey(editable=False, on_delete=django.db.models.deletion.PROTECT, related_name="employee_documents", to="core.company"),
        ),
        migrations.AddIndex(
            model_name="employeedocument",
            index=models.Index(fields=["company", "active", "document_status", "expiry_date", "id"], name="hr_document_compliance_idx"),
        ),
        migrations.AddConstraint(
            model_name="documenttype",
            constraint=models.UniqueConstraint(fields=("company", "name"), name="unique_document_type_name_per_company"),
        ),
        migrations.AddConstraint(
            model_name="employeedocument",
            constraint=models.UniqueConstraint(condition=models.Q(("document_code", ""), _negated=True), fields=("company", "document_code"), name="unique_employee_document_code_company"),
        ),
        migrations.AddConstraint(
            model_name="employeedocument",
            constraint=models.UniqueConstraint(condition=models.Q(("attachment_checksum", ""), _negated=True), fields=("employee", "document_type", "attachment_checksum"), name="unique_employee_document_content"),
        ),
        migrations.CreateModel(
            name="EmployeeDocumentNotification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("recipient_email", models.EmailField(max_length=254)),
                ("recipient_role", models.CharField(choices=[("employee", "Employee"), ("manager", "Manager"), ("delegate", "Specific Employee")], max_length=12)),
                ("scheduled_for", models.DateField()),
                ("status", models.CharField(choices=[("queued", "Queued"), ("processing", "Processing"), ("sent", "Sent"), ("failed", "Failed")], default="queued", max_length=12)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("last_error", models.TextField(blank=True)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("document", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="notifications", to="gsshop_hr.employeedocument")),
            ],
            options={
                "ordering": ["scheduled_for", "pk"],
                "indexes": [models.Index(fields=["status", "scheduled_for", "id"], name="hr_doc_notify_queue_idx")],
                "constraints": [models.UniqueConstraint(fields=("document", "recipient_email", "scheduled_for"), name="unique_employee_document_notification")],
            },
        ),
        migrations.CreateModel(
            name="EmployeeDocumentBulkUploadLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=1)),
                ("file_data", models.BinaryField()),
                ("file_name", models.CharField(max_length=255)),
                ("content_type", models.CharField(blank=True, max_length=120)),
                ("file_size", models.PositiveIntegerField(default=0)),
                ("file_checksum", models.CharField(blank=True, max_length=64)),
                ("issue_date", models.DateField(blank=True, null=True)),
                ("expiry_date", models.DateField(blank=True, null=True)),
                ("status", models.CharField(choices=[("ready", "Ready"), ("missing", "Missing Info"), ("duplicate", "Duplicate"), ("invalid", "Invalid")], default="missing", max_length=20)),
                ("status_message", models.CharField(blank=True, max_length=255)),
                ("import_error", models.CharField(blank=True, max_length=255)),
                ("batch", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gsshop_hr.employeedocumentbulkupload")),
                ("document_type", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="bulk_upload_lines", to="gsshop_hr.documenttype")),
                ("employee", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="document_bulk_upload_lines", to="core.employee")),
                ("existing_document", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="duplicate_bulk_upload_lines", to="gsshop_hr.employeedocument")),
                ("imported_document", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="bulk_imported_lines", to="gsshop_hr.employeedocument")),
            ],
            options={
                "ordering": ["batch_id", "sequence", "pk"],
                "indexes": [models.Index(fields=["batch", "status", "id"], name="hr_doc_bulk_line_idx")],
                "constraints": [models.UniqueConstraint(fields=("batch", "sequence"), name="unique_document_bulk_line_sequence")],
            },
        ),
        migrations.AlterField(
            model_name="employeedocumenthistory",
            name="document",
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="history", to="gsshop_hr.employeedocument"),
        ),
    ]
