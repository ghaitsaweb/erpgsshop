"""Bounded HMX-compatible processing for employee-document bulk uploads."""

from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import (
    EmployeeDocument,
    EmployeeDocumentBulkUpload,
    EmployeeDocumentBulkUploadLine,
)


MAX_FILES_PER_BATCH = 100
MAX_EXISTING_DOCUMENT_SCAN = 1_000


def _content_is_valid(line):
    suffix = Path(line.file_name).suffix.lower()
    header = bytes(line.file_data or b"")[:8]
    return {
        ".pdf": header.startswith(b"%PDF-"),
        ".png": header == b"\x89PNG\r\n\x1a\n",
        ".jpg": header.startswith(b"\xff\xd8\xff"),
    }.get(suffix, False)


def _existing_documents(lines):
    pairs = {
        (line.employee_id, line.document_type_id)
        for line in lines
        if line.employee_id and line.document_type_id
    }
    pair_filter = Q()
    for employee_id, document_type_id in pairs:
        pair_filter |= Q(employee_id=employee_id, document_type_id=document_type_id)
    if not pairs:
        return {}
    rows = list(
        EmployeeDocument.objects.filter(pair_filter)
        .order_by("pk")
        .values_list("pk", "employee_id", "document_type_id")[: MAX_EXISTING_DOCUMENT_SCAN + 1]
    )
    if len(rows) > MAX_EXISTING_DOCUMENT_SCAN:
        raise ValidationError(
            "The selected employee/document-type pairs contain too many historical versions to process safely."
        )
    existing = {}
    for document_id, employee_id, document_type_id in rows:
        existing.setdefault((employee_id, document_type_id), document_id)
    return existing


def _classify_lines(batch, lines):
    existing = _existing_documents(lines)
    seen_pairs = set()
    today = timezone.localdate()
    for line in lines:
        line.existing_document_id = None
        line.import_error = ""
        if not _content_is_valid(line):
            line.status = line.Status.INVALID
            line.status_message = "File type or file content is not allowed."
            continue
        if not line.employee_id or not line.document_type_id:
            line.status = line.Status.MISSING
            line.status_message = "Employee and document type are required."
            continue
        if (
            line.employee.company_id != batch.company_id
            or line.document_type.company_id != batch.company_id
        ):
            line.status = line.Status.INVALID
            line.status_message = "Employee and document type must belong to the batch company."
            continue
        if line.issue_date and line.issue_date > today:
            line.status = line.Status.INVALID
            line.status_message = "The issue date cannot be in the future."
            continue
        if line.issue_date and line.expiry_date and line.expiry_date <= line.issue_date:
            line.status = line.Status.INVALID
            line.status_message = "Expiry must be after the issue date."
            continue
        if line.document_type.has_expiry and not line.expiry_date:
            line.status = line.Status.MISSING
            line.status_message = "This document type requires an expiry date."
            continue
        pair = (line.employee_id, line.document_type_id)
        if pair in existing or pair in seen_pairs:
            line.status = line.Status.DUPLICATE
            line.existing_document_id = existing.get(pair)
            line.status_message = "Duplicate document found."
            continue
        seen_pairs.add(pair)
        line.status = line.Status.READY
        line.status_message = "Ready to import."


@transaction.atomic
def process_employee_document_bulk_upload(record, actor):
    batch = (
        EmployeeDocumentBulkUpload.objects.select_for_update()
        .select_related("company")
        .get(pk=record.pk)
    )
    if batch.status not in {batch.Status.DRAFT, batch.Status.PROCESSED}:
        raise ValidationError("Only a Draft or Processed bulk upload can process files.")
    lines = list(
        EmployeeDocumentBulkUploadLine.objects.select_for_update()
        .filter(batch=batch)
        .select_related("employee", "document_type")
        .order_by("sequence", "pk")[: MAX_FILES_PER_BATCH + 1]
    )
    if not lines:
        raise ValidationError("Upload at least one document before processing files.")
    if len(lines) > MAX_FILES_PER_BATCH:
        raise ValidationError(f"A bulk upload supports at most {MAX_FILES_PER_BATCH} files.")
    _classify_lines(batch, lines)
    now = timezone.now()
    for line in lines:
        line.updated_at = now
    EmployeeDocumentBulkUploadLine.objects.bulk_update(
        lines,
        ["status", "status_message", "existing_document", "import_error", "updated_at"],
        batch_size=100,
    )
    counts = {choice: 0 for choice in EmployeeDocumentBulkUploadLine.Status.values}
    for line in lines:
        counts[line.status] += 1
    batch.status = batch.Status.PROCESSED
    batch.total_files = len(lines)
    batch.ready_count = counts[EmployeeDocumentBulkUploadLine.Status.READY]
    batch.missing_count = counts[EmployeeDocumentBulkUploadLine.Status.MISSING]
    batch.duplicate_count = counts[EmployeeDocumentBulkUploadLine.Status.DUPLICATE]
    batch.invalid_count = counts[EmployeeDocumentBulkUploadLine.Status.INVALID]
    batch.total_rows = len(lines)
    batch.failed_rows = batch.missing_count + batch.duplicate_count + batch.invalid_count
    batch.processed_by = actor
    batch.save(update_fields=[
        "status", "total_files", "ready_count", "missing_count", "duplicate_count",
        "invalid_count", "total_rows", "failed_rows", "processed_by", "updated_at",
    ])
    return batch


@transaction.atomic
def apply_employee_document_bulk_upload(record, actor):
    batch = (
        EmployeeDocumentBulkUpload.objects.select_for_update()
        .select_related("company")
        .get(pk=record.pk)
    )
    if batch.status != batch.Status.PROCESSED:
        raise ValidationError("Process the files before applying documents.")
    batch = process_employee_document_bulk_upload(batch, actor)
    lines = list(
        EmployeeDocumentBulkUploadLine.objects.select_for_update()
        .filter(batch=batch)
        .select_related("employee", "document_type")
        .order_by("sequence", "pk")[: MAX_FILES_PER_BATCH + 1]
    )
    if len(lines) > MAX_FILES_PER_BATCH:
        raise ValidationError(f"A bulk upload supports at most {MAX_FILES_PER_BATCH} files.")
    blocked = [line for line in lines if line.status != line.Status.READY]
    if blocked:
        raise ValidationError(
            "Resolve every missing, duplicate, or invalid line before applying documents."
        )
    for line in lines:
        document = EmployeeDocument(
            employee=line.employee,
            document_type=line.document_type,
            name=f"{line.employee.name} - {line.document_type.name}",
            issued_date=line.issue_date,
            expiry_date=line.expiry_date,
            attachment_name=line.file_name,
            attachment_content_type=line.content_type or "application/octet-stream",
            attachment_content=line.file_data,
            attachment_checksum=line.file_checksum,
        )
        document.full_clean()
        document.save()
        line.imported_document = document
        line.import_error = ""
        line.updated_at = timezone.now()
    EmployeeDocumentBulkUploadLine.objects.bulk_update(
        lines,
        ["imported_document", "import_error", "updated_at"],
        batch_size=100,
    )
    batch.status = batch.Status.DONE
    batch.imported_count = len(lines)
    batch.successful_rows = len(lines)
    batch.failed_rows = 0
    batch.completed_at = timezone.now()
    batch.processed_by = actor
    batch.save(update_fields=[
        "status", "imported_count", "successful_rows", "failed_rows",
        "completed_at", "processed_by", "updated_at",
    ])
    return batch
