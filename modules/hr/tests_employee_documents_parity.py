from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from django.utils.datastructures import MultiValueDict

from core.models import Company, Employee

from .document_bulk_upload import (
    apply_employee_document_bulk_upload,
    process_employee_document_bulk_upload,
)
from .document_lifecycle import (
    refresh_employee_document_compliance,
    transition_employee_document,
)
from .document_notifications import (
    dispatch_document_expiry_notifications,
    queue_document_expiry_notifications,
)
from .forms import EmployeeDocumentBulkUploadForm
from .models import (
    Department,
    DocumentType,
    EmployeeDocument,
    EmployeeDocumentBulkUpload,
    EmployeeDocumentBulkUploadLine,
    EmployeeDocumentHistory,
    EmployeeDocumentNotification,
    JobPosition,
)


PDF_BYTES = b"%PDF-1.4\nEmployee document\n%%EOF"


class EmployeeDocumentParityTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.actor = get_user_model().objects.create_superuser(
            username="document-manager",
            email="document-manager@example.test",
            password="test-password-123",
        )
        self.client.force_login(self.actor)
        self.company = Company.objects.create(code="DOC", name="Document Company")
        self.department = Department.objects.create(
            company=self.company, code="HR", name="Human Resources"
        )
        self.job = JobPosition.objects.create(
            company=self.company,
            department=self.department,
            code="HR-OFFICER",
            name="HR Officer",
        )
        self.manager = Employee.objects.create(
            company=self.company,
            employee_id="DOC-MANAGER",
            name="Document Manager",
            email="manager@example.test",
        )
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="DOC-EMPLOYEE",
            name="Document Employee",
            email="employee@example.test",
            supervisor=self.manager,
            department_record=self.department,
            job_position=self.job,
        )
        self.delegate = Employee.objects.create(
            company=self.company,
            employee_id="DOC-DELEGATE",
            name="Document Delegate",
            email="delegate@example.test",
        )

    def _type(self, code="IDENTITY", **values):
        defaults = {
            "name": f"{code.title()} Document",
            "category": DocumentType.Category.IDENTITY,
            "allow_multiple_versions": True,
        }
        defaults.update(values)
        return DocumentType.objects.create(company=self.company, code=code, **defaults)

    def _document(self, kind, *, suffix=1, expiry_date=None):
        return EmployeeDocument.objects.create(
            employee=self.employee,
            document_type=kind,
            document_number=f"DOC-{suffix}",
            expiry_date=expiry_date,
            attachment_name=f"document-{suffix}.pdf",
            attachment_content_type="application/pdf",
            attachment_content=PDF_BYTES + str(suffix).encode(),
            attachment_checksum=f"{suffix:064d}",
        )

    def test_document_type_expiry_configuration_is_required(self):
        kind = DocumentType(
            company=self.company,
            code="EXPIRY",
            name="Expiry Document",
            has_expiry=True,
        )
        with self.assertRaises(ValidationError) as caught:
            kind.full_clean()
        self.assertIn("expiry_notification_days", caught.exception.message_dict)
        self.assertIn("notify_frequency", caught.exception.message_dict)

    def test_active_document_gets_code_snapshots_validity_and_compliance(self):
        kind = self._type(
            mandatory=True,
            has_expiry=True,
            expiry_notification_days=30,
            notify_frequency=DocumentType.NotifyFrequency.WEEKLY,
            allow_multiple_versions=False,
        )
        document = self._document(kind, expiry_date=self.today + timedelta(days=10))
        self.assertRegex(
            document.document_code,
            rf"^DOC/EMP/{self.today.year:04d}/{self.today.month:02d}/\d{{3}}$",
        )
        self.assertEqual(document.company_id, self.company.pk)
        self.assertEqual(document.department_id, self.department.pk)
        self.assertEqual(document.job_position_id, self.job.pk)
        self.assertEqual(document.category, DocumentType.Category.IDENTITY)
        self.assertEqual(document.status, EmployeeDocument.Status.ACTIVE)
        self.assertTrue(document.verified)
        self.assertEqual(document.document_status, EmployeeDocument.DocumentStatus.EXPIRING)
        self.assertEqual(document.compliance_status, EmployeeDocument.ComplianceStatus.COMPLIANT)
        self.assertTrue(document.is_compliant)
        self.assertEqual(document.expiry_window_start, self.today - timedelta(days=20))

    def test_active_delete_is_blocked_but_archived_delete_cascades_derived_rows(self):
        kind = self._type()
        document = self._document(kind)
        with self.assertRaises(ValidationError):
            document.delete()
        transition_employee_document(document, "archive", self.actor)
        document.refresh_from_db()
        history_id = document.history.get().pk
        document.delete()
        self.assertFalse(EmployeeDocument.objects.filter(pk=document.pk).exists())
        self.assertFalse(EmployeeDocumentHistory.objects.filter(pk=history_id).exists())

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_expiry_reminders_are_bounded_idempotent_and_advance_schedule(self):
        kind = self._type(
            mandatory=True,
            has_expiry=True,
            expiry_notification_days=30,
            notify_frequency=DocumentType.NotifyFrequency.WEEKLY,
            notify_employee=True,
            notify_manager=True,
        )
        kind.notified_employees.add(self.delegate)
        document = self._document(kind, expiry_date=self.today + timedelta(days=10))
        first = queue_document_expiry_notifications(today=self.today, batch_size=10)
        second = queue_document_expiry_notifications(today=self.today, batch_size=10)
        self.assertEqual(first["created"], 3)
        self.assertEqual(second["created"], 0)
        self.assertEqual(EmployeeDocumentNotification.objects.count(), 3)
        self.assertEqual(dispatch_document_expiry_notifications(today=self.today, batch_size=10), 3)
        self.assertEqual(len(mail.outbox), 3)
        document.refresh_from_db()
        self.assertEqual(document.last_notification_date, self.today)
        self.assertEqual(document.next_notification_date, self.today + timedelta(days=7))

    def test_compliance_refresh_query_count_does_not_grow_with_rows(self):
        kind = self._type(
            mandatory=True,
            has_expiry=True,
            expiry_notification_days=30,
            notify_frequency=DocumentType.NotifyFrequency.MONTHLY,
        )
        for number in range(1, 3):
            self._document(kind, suffix=number, expiry_date=self.today + timedelta(days=number))
        with CaptureQueriesContext(connection) as small:
            refresh_employee_document_compliance(today=self.today, batch_size=100)
        for number in range(3, 13):
            self._document(kind, suffix=number, expiry_date=self.today + timedelta(days=number))
        with CaptureQueriesContext(connection) as large:
            refresh_employee_document_compliance(today=self.today, batch_size=100)
        self.assertEqual(len(small), len(large))

    def test_bulk_upload_process_and_apply_create_employee_document(self):
        kind = self._type(code="BULK")
        form = EmployeeDocumentBulkUploadForm(
            data={
                "name": "Identity Import",
                "company": self.company.pk,
                "employee": self.employee.pk,
                "document_type": kind.pk,
            },
            files=MultiValueDict({
                "documents": [SimpleUploadedFile(
                    "identity.pdf", PDF_BYTES, content_type="application/pdf"
                )]
            }),
        )
        self.assertTrue(form.is_valid(), form.errors)
        batch = form.save(commit=False)
        batch.save()
        form.save_m2m()
        self.assertEqual(batch.lines.count(), 1)
        process_employee_document_bulk_upload(batch, self.actor)
        batch.refresh_from_db()
        self.assertEqual((batch.status, batch.ready_count), (batch.Status.PROCESSED, 1))
        apply_employee_document_bulk_upload(batch, self.actor)
        batch.refresh_from_db()
        line = batch.lines.select_related("imported_document").get()
        self.assertEqual(batch.status, batch.Status.DONE)
        self.assertEqual(batch.imported_count, 1)
        self.assertEqual(line.imported_document.employee_id, self.employee.pk)
        self.assertEqual(line.imported_document.attachment_name, "identity.pdf")

    def test_bulk_upload_classifies_missing_duplicate_and_invalid_lines(self):
        kind = self._type(code="BULK-CHECK")
        existing = self._document(kind)
        batch = EmployeeDocumentBulkUpload.objects.create(
            company=self.company,
            name="Validation Import",
        )
        EmployeeDocumentBulkUploadLine.objects.bulk_create([
            EmployeeDocumentBulkUploadLine(
                batch=batch,
                sequence=1,
                file_data=PDF_BYTES,
                file_name="duplicate.pdf",
                file_size=len(PDF_BYTES),
                file_checksum="1" * 64,
                employee=self.employee,
                document_type=kind,
            ),
            EmployeeDocumentBulkUploadLine(
                batch=batch,
                sequence=2,
                file_data=b"plain text",
                file_name="invalid.txt",
                file_size=10,
                file_checksum="2" * 64,
                employee=self.employee,
                document_type=kind,
            ),
            EmployeeDocumentBulkUploadLine(
                batch=batch,
                sequence=3,
                file_data=PDF_BYTES,
                file_name="missing.pdf",
                file_size=len(PDF_BYTES),
                file_checksum="3" * 64,
            ),
        ])
        process_employee_document_bulk_upload(batch, self.actor)
        batch.refresh_from_db()
        self.assertEqual((batch.duplicate_count, batch.invalid_count, batch.missing_count), (1, 1, 1))
        duplicate = batch.lines.get(sequence=1)
        self.assertEqual(duplicate.existing_document_id, existing.pk)
        with self.assertRaises(ValidationError):
            apply_employee_document_bulk_upload(batch, self.actor)

    def test_compliance_dashboard_filters_and_links_module_actions(self):
        kind = self._type(
            mandatory=True,
            has_expiry=True,
            expiry_notification_days=30,
            notify_frequency=DocumentType.NotifyFrequency.WEEKLY,
            allow_multiple_versions=False,
        )
        self._document(kind, expiry_date=self.today + timedelta(days=10))
        response = self.client.get("/app/employee-documents/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Manage Employee Documents")
        self.assertContains(response, "All Departments")
        self.assertContains(response, "All Document Types")
        self.assertContains(response, "All Compliance")
        self.assertContains(response, "Bulk Upload")
        self.assertContains(response, "Replace")
        self.assertEqual(self.client.get("/app/employee-documents/?view=table").status_code, 200)

    def test_replace_shortcut_locks_identity_and_creates_new_version(self):
        kind = self._type(code="REPLACE", allow_multiple_versions=False)
        old = self._document(kind)
        page = self.client.get(f"/app/employee-documents/new/?replace={old.pk}")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, f'name="replacement_document" value="{old.pk}"', html=False)
        response = self.client.post(
            f"/app/employee-documents/new/?replace={old.pk}",
            {
                "replacement_document": old.pk,
                "name": "Replacement",
                "document_number": "REPLACEMENT-2",
                "attachment": SimpleUploadedFile(
                    "replacement.pdf",
                    PDF_BYTES + b" replacement",
                    content_type="application/pdf",
                ),
            },
        )
        self.assertEqual(response.status_code, 302)
        old.refresh_from_db()
        replacement = EmployeeDocument.objects.exclude(pk=old.pk).get(document_type=kind)
        self.assertEqual(old.status, EmployeeDocument.Status.REPLACED)
        self.assertEqual(replacement.parent_document_id, old.pk)
        self.assertEqual(replacement.version, 2)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_manual_reminder_action_is_only_available_for_expiring_document(self):
        kind = self._type(
            code="REMINDER",
            has_expiry=True,
            expiry_notification_days=30,
            notify_frequency=DocumentType.NotifyFrequency.WEEKLY,
        )
        expiring = self._document(kind, expiry_date=self.today + timedelta(days=5))
        page = self.client.get(f"/app/employee-documents/{expiring.pk}/edit/")
        self.assertContains(page, "Send Expiry Reminder")
        response = self.client.post(
            f"/app/employee-documents/{expiring.pk}/action/send-reminder/"
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        expiring.refresh_from_db()
        self.assertEqual(expiring.last_notification_date, self.today)

