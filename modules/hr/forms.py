from pathlib import Path
from io import BytesIO
from zipfile import BadZipFile, ZipFile
from hashlib import sha256
from datetime import timedelta
import re

from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.forms.models import BaseInlineFormSet
from django.db.models import Max, Q
from django.urls import reverse
from django.utils import timezone

from core.forms import SearchableMasterWidget, StyledModelForm

from .change_requests import clean_requested_value, serialize_employee_value
from .employee_change_fields import CHANGE_REQUEST_FIELDS
from .models import (
    AttendanceChangeRequest,
    AttendanceChangeRequestLine,
    CareerTransitionRequest,
    CashAdvance,
    CashAdvanceLine,
    ContractAllowance,
    ContractAttachment,
    ContractOvertimeComponent,
    DisciplinaryStage,
    EmployeeChangeRequest,
    EmployeeChangeRequestLine,
    EmployeeDocument,
    EmployeeDocumentBulkUpload,
    EmployeeDocumentBulkUploadLine,
    EmployeeDisciplinary,
    EmployeeChecklist,
    EmployeeChecklistTemplate,
    EmployeeOffboarding,
    EmployeeOnboarding,
    ExpenseProduct,
    EmploymentContract,
    HRSetting,
    LeaveAllocation,
    LeaveAllocationRequest,
    LeaveEncashment,
    LeaveRequest,
    LifecycleStatus,
    RawAttendance,
    TrainingConduct,
    TrainingConductParticipant,
    TrainingConductSchedule,
)


DISCIPLINARY_LETTER_VARIABLES = {
    "case.reference",
    "case.incident_date",
    "case.expiry_date",
    "case.violation",
    "case.status",
    "employee.employee_id",
    "employee.name",
    "employee.email",
    "employee.department",
    "employee.position",
    "stage.code",
    "stage.name",
    "stage.level",
    "company.code",
    "company.name",
}


class EmployeeChecklistForm(StyledModelForm):
    class Meta:
        model = EmployeeChecklist
        fields = [
            "company",
            "name",
            "lifecycle",
            "activity_type",
            "responsible_user",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["responsible_user"].required = True

    def clean(self):
        cleaned = super().clean()
        self.instance.requires_evidence = (
            cleaned.get("activity_type") == EmployeeChecklist.ActivityType.UPLOAD_DOCUMENT
        )
        return cleaned


class _LifecycleChecklistForm(StyledModelForm):
    target_lifecycle = None

    class Meta:
        model = EmployeeChecklistTemplate
        fields = ["company", "name", "departments", "checklist_lines"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        company_id = None
        if self.is_bound and str(self.data.get("company", "")).isdecimal():
            company_id = int(self.data["company"])
        elif self.instance and self.instance.pk:
            company_id = self.instance.company_id
        if company_id:
            self.fields["departments"].queryset = self.fields["departments"].queryset.filter(
                company_id=company_id
            )
            self.fields["checklist_lines"].queryset = EmployeeChecklist.objects.filter(
                company_id=company_id,
                lifecycle=self.target_lifecycle,
                active=True,
            ).order_by("sequence", "name", "pk")
        else:
            self.fields["departments"].queryset = self.fields["departments"].queryset.none()
            self.fields["checklist_lines"].queryset = EmployeeChecklist.objects.none()

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        departments = cleaned.get("departments")
        checklist_lines = cleaned.get("checklist_lines")
        if not departments:
            self.add_error("departments", "Select at least one department.")
        if not checklist_lines:
            self.add_error("checklist_lines", "Select at least one checklist line.")
        if company and departments and departments.exclude(company=company).exists():
            self.add_error("departments", "Every department must belong to the template company.")
        if company and checklist_lines and checklist_lines.exclude(
            company=company,
            lifecycle=self.target_lifecycle,
        ).exists():
            self.add_error(
                "checklist_lines",
                "Every checklist line must belong to the template company and lifecycle.",
            )
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.lifecycle = self.target_lifecycle
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class OnboardingChecklistForm(_LifecycleChecklistForm):
    target_lifecycle = EmployeeChecklist.Lifecycle.ONBOARDING


class OffboardingChecklistForm(_LifecycleChecklistForm):
    target_lifecycle = EmployeeChecklist.Lifecycle.OFFBOARDING


class EmployeeOnboardingForm(StyledModelForm):
    class Meta:
        model = EmployeeOnboarding
        fields = [
            "employee", "start_date", "end_date", "owner", "checklist_template",
            "checklist_weight", "asset_checklist_weight", "elearning_weight",
            "training_weight", "notes",
        ]
        widgets = {"notes": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["end_date"].required = True
        self.fields["checklist_template"].required = True
        employee_id = None
        if self.is_bound and str(self.data.get("employee", "")).isdecimal():
            employee_id = int(self.data["employee"])
        elif self.instance and self.instance.employee_id:
            employee_id = self.instance.employee_id
        templates = EmployeeChecklistTemplate.objects.filter(
            lifecycle=EmployeeChecklist.Lifecycle.ONBOARDING
        )
        if employee_id:
            from core.models import Employee

            employee = Employee.objects.filter(pk=employee_id).only(
                "company_id", "department_record_id"
            ).first()
            if employee:
                templates = templates.filter(company_id=employee.company_id)
                if employee.department_record_id:
                    templates = templates.filter(departments=employee.department_record_id)
                else:
                    templates = templates.none()
            else:
                templates = templates.none()
        else:
            templates = templates.none()
        self.fields["checklist_template"].queryset = templates.distinct().order_by("name", "pk")

    def clean(self):
        cleaned = super().clean()
        employee = cleaned.get("employee")
        if employee and self.instance.status == LifecycleStatus.DRAFT:
            duplicate = EmployeeOnboarding.objects.filter(
                employee=employee,
                status__in=[
                    LifecycleStatus.SUBMITTED,
                    LifecycleStatus.CONFIRM,
                    LifecycleStatus.OVERDUE,
                ],
            ).exclude(pk=self.instance.pk)
            if duplicate.exists():
                self.add_error("employee", "This employee already has an active onboarding process.")
        start_date = cleaned.get("start_date")
        end_date = cleaned.get("end_date")
        if start_date and end_date and end_date < start_date:
            self.add_error("end_date", "End date cannot be earlier than start date.")
        total_weightage = sum(
            cleaned.get(field) or 0
            for field in (
                "checklist_weight", "asset_checklist_weight",
                "elearning_weight", "training_weight",
            )
        )
        if total_weightage > 100:
            self.add_error("checklist_weight", "Maximum Total Weightage is 100.")
        return cleaned


class EmployeeOffboardingForm(StyledModelForm):
    class Meta:
        model = EmployeeOffboarding
        fields = [
            "employee", "start_date", "last_working_date", "owner", "checklist_template",
            "checklist_weight", "asset_checklist_weight", "exit_interview_weight",
            "notes",
        ]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 5}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["checklist_template"].required = True
        employee_id = None
        if self.is_bound and str(self.data.get("employee", "")).isdecimal():
            employee_id = int(self.data["employee"])
        elif self.instance and self.instance.employee_id:
            employee_id = self.instance.employee_id
        templates = EmployeeChecklistTemplate.objects.filter(
            lifecycle=EmployeeChecklist.Lifecycle.OFFBOARDING
        )
        if employee_id:
            from core.models import Employee

            employee = Employee.objects.filter(pk=employee_id).only(
                "company_id", "department_record_id"
            ).first()
            if employee:
                templates = templates.filter(company_id=employee.company_id)
                if employee.department_record_id:
                    templates = templates.filter(departments=employee.department_record_id)
                else:
                    templates = templates.none()
            else:
                templates = templates.none()
        else:
            templates = templates.none()
        self.fields["checklist_template"].queryset = templates.distinct().order_by("name", "pk")

    def clean(self):
        cleaned = super().clean()
        employee = cleaned.get("employee")
        if employee and self.instance.status == LifecycleStatus.DRAFT:
            duplicate = EmployeeOffboarding.objects.filter(
                employee=employee,
                status__in=[
                    LifecycleStatus.SUBMITTED,
                    LifecycleStatus.CONFIRM,
                    LifecycleStatus.OVERDUE,
                ],
            ).exclude(pk=self.instance.pk)
            if duplicate.exists():
                self.add_error("employee", "This employee already has an active offboarding process.")
        start_date = cleaned.get("start_date")
        end_date = cleaned.get("last_working_date")
        if start_date and end_date and end_date < start_date:
            self.add_error("last_working_date", "End date cannot be earlier than start date.")
        total_weightage = sum(
            cleaned.get(field) or 0
            for field in (
                "checklist_weight", "asset_checklist_weight", "exit_interview_weight",
            )
        )
        if total_weightage > 100:
            self.add_error("checklist_weight", "Maximum Total Weightage is 100.")
        return cleaned


class EmployeeDisciplinaryForm(StyledModelForm):
    class Meta:
        model = EmployeeDisciplinary
        fields = [
            "employee",
            "stage",
            "incident_date",
            "violation",
            "action_taken",
            "send_email_notification",
            "notes",
        ]
        labels = {
            "incident_date": "Disciplined date",
            "violation": "Reason of disciplinary",
            "action_taken": "Management action / notes",
            "send_email_notification": "Send updates via email",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current_stage_id = self.instance.stage_id if self.instance and self.instance.pk else None
        self.fields["stage"].queryset = DisciplinaryStage.objects.filter(active=True)
        if current_stage_id:
            self.fields["stage"].queryset = DisciplinaryStage.objects.filter(
                Q(active=True) | Q(pk=current_stage_id)
            )
        self.fields["stage"].required = True
        self.fields["incident_date"].widget.attrs["max"] = timezone.localdate().isoformat()

    def clean(self):
        cleaned = super().clean()
        employee = cleaned.get("employee")
        stage = cleaned.get("stage")
        if employee and stage and employee.company_id != stage.company_id:
            self.add_error("stage", "Disciplinary stage must belong to the employee company.")
        if stage and not stage.active and stage.pk != self.instance.stage_id:
            self.add_error("stage", "Select an active disciplinary stage.")
        if employee:
            self.instance.company_id = employee.company_id
        return cleaned


class DisciplinaryStageForm(StyledModelForm):
    class Meta:
        model = DisciplinaryStage
        fields = [
            "company",
            "code",
            "name",
            "sequence",
            "validity_months",
            "send_email",
            "letter_content",
            "active",
        ]
        labels = {
            "sequence": "Disciplinary stage level",
            "validity_months": "Valid for months",
            "send_email": "Email by default",
        }
        widgets = {
            "letter_content": forms.Textarea(attrs={"rows": 12, "data-letter-template": "disciplinary"}),
        }

    def clean_letter_content(self):
        content = self.cleaned_data.get("letter_content", "")
        variables = set(re.findall(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}", content))
        invalid = sorted(variables - DISCIPLINARY_LETTER_VARIABLES)
        if invalid:
            raise forms.ValidationError(
                "These variables are not available: " + ", ".join(invalid)
            )
        return content


class CashAdvanceForm(StyledModelForm):
    class Meta:
        model = CashAdvance
        fields = [
            "employee", "number", "request_date", "purpose", "settlement_due_date",
            "expected_use_date", "disbursement_method", "payroll_period", "payroll_period_line",
        ]


class CashAdvanceLineForm(StyledModelForm):
    product = forms.ModelChoiceField(
        queryset=ExpenseProduct.objects.filter(active=True, activity_type=ExpenseProduct.ActivityType.ADVANCE),
        widget=SearchableMasterWidget(),
    )
    subtotal_display = forms.DecimalField(label="Subtotal", required=False, disabled=True, decimal_places=2)

    class Meta:
        model = CashAdvanceLine
        fields = ["sequence", "product", "quantity", "request_amount"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].widget.attrs.update({
            "data-master-search-url": reverse("expense_product_search"),
            "data-master-search-placeholder": "Search advance product...",
        })
        if self.instance and self.instance.product_id:
            product = self.instance.product
            self.fields["product"].widget.attrs["data-initial-label"] = f"{product.code} — {product.name}"
            self.fields["subtotal_display"].initial = self.instance.subtotal


class CashAdvanceLineFormSet(BaseInlineFormSet):
    total_amount = Decimal("0.00")

    def clean(self):
        super().clean()
        posted_ids = [
            value for form in self.forms
            if (value := form.data.get(form.add_prefix("id")))
        ]
        if len(posted_ids) != len(set(posted_ids)) or any(not value.isdecimal() for value in posted_ids):
            raise forms.ValidationError("Invalid advance line references.")
        allowed_ids = set(CashAdvanceLine.objects.filter(
            advance_id=self.instance.pk, pk__in=posted_ids
        ).values_list("pk", flat=True)) if self.instance.pk else set()
        if {int(value) for value in posted_ids} != allowed_ids:
            raise forms.ValidationError("Advance line does not belong to this document.")
        if any(self.errors):
            return
        active = [data for data in self.cleaned_data if data and not data.get("DELETE")]
        if not active:
            raise forms.ValidationError("Add at least one advance request line.")
        product_ids = [data["product"].pk for data in active]
        if len(product_ids) != len(set(product_ids)):
            raise forms.ValidationError("Use each advance product once; increase its quantity instead.")
        self.total_amount = sum(
            (
                (data["quantity"] * data["request_amount"]).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                for data in active
            ),
            Decimal("0.00"),
        )


class EmployeeDocumentForm(StyledModelForm):
    replacement_document = forms.IntegerField(required=False, widget=forms.HiddenInput)
    attachment = forms.FileField(
        required=False,
        help_text="PDF, PNG, JPEG, Word, or DOCX file; maximum 10 MB. An existing file remains unless replaced.",
    )

    class Meta:
        model = EmployeeDocument
        fields = [
            "employee", "document_type", "name", "document_number", "issued_date",
            "expiry_date", "attachment_url", "notes",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        replacement_id = self.data.get("replacement_document") or self.initial.get("replacement_document")
        if str(replacement_id or "").isdecimal():
            self.fields["employee"].disabled = True
            self.fields["document_type"].disabled = True

    def clean_attachment(self):
        attachment = self.cleaned_data.get("attachment")
        if not attachment:
            return attachment
        if attachment.size == 0 or attachment.size > 10 * 1024 * 1024:
            raise forms.ValidationError("Attachment must be between 1 byte and 10 MB.")
        suffix = Path(attachment.name).suffix.lower()
        if suffix not in {".pdf", ".png", ".jpg", ".jpeg", ".doc", ".docx"}:
            raise forms.ValidationError("Attachment type is not allowed.")
        header = attachment.read(8)
        attachment.seek(0)
        valid = {
            ".pdf": header.startswith(b"%PDF-"),
            ".png": header == b"\x89PNG\r\n\x1a\n",
            ".jpg": header.startswith(b"\xff\xd8\xff"),
            ".jpeg": header.startswith(b"\xff\xd8\xff"),
            ".doc": header == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
        }
        if suffix == ".docx":
            try:
                with ZipFile(BytesIO(attachment.read())) as archive:
                    names = set(archive.namelist())
                valid[".docx"] = "[Content_Types].xml" in names and "word/document.xml" in names
            except BadZipFile:
                valid[".docx"] = False
            finally:
                attachment.seek(0)
        if not valid.get(suffix, False):
            raise forms.ValidationError("Attachment content does not match its file type.")
        return attachment

    def clean(self):
        cleaned = super().clean()
        replacement_id = cleaned.get("replacement_document")
        if not replacement_id:
            return cleaned
        replacement = EmployeeDocument.objects.select_related("document_type").filter(
            pk=replacement_id,
            status=EmployeeDocument.Status.ACTIVE,
            is_latest_version=True,
            document_type__allow_multiple_versions=False,
        ).first()
        if replacement is None:
            raise forms.ValidationError("The document selected for replacement is no longer replaceable.")
        if (
            cleaned.get("employee") != replacement.employee
            or cleaned.get("document_type") != replacement.document_type
        ):
            raise forms.ValidationError("A replacement must keep the original employee and document type.")
        if not cleaned.get("attachment"):
            self.add_error("attachment", "Upload a replacement file before saving the new version.")
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        attachment = self.cleaned_data.get("attachment")
        if attachment:
            instance.attachment_name = Path(attachment.name).name[:255]
            instance.attachment_content_type = {
                ".pdf": "application/pdf",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".doc": "application/msword",
                ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            }[Path(attachment.name).suffix.lower()]
            attachment.seek(0)
            instance.attachment_content = attachment.read()
            instance.attachment_checksum = sha256(instance.attachment_content).hexdigest()
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class EmployeeDocumentMultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class EmployeeDocumentMultipleFileField(forms.FileField):
    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data] if data else []
        return [super(EmployeeDocumentMultipleFileField, self).clean(item, initial) for item in files]


class EmployeeDocumentBulkUploadForm(StyledModelForm):
    MAX_FILES = 100
    MAX_FILE_SIZE = 10 * 1024 * 1024
    MAX_TOTAL_SIZE = 100 * 1024 * 1024

    documents = EmployeeDocumentMultipleFileField(
        required=False,
        label="Documents",
        widget=EmployeeDocumentMultipleFileInput(
            attrs={"accept": ".pdf,.jpg,.jpeg,.png"},
        ),
        help_text="PDF, JPG, or PNG; maximum 10 MB each, 100 files/100 MB per batch.",
    )

    class Meta:
        model = EmployeeDocumentBulkUpload
        fields = [
            "name", "notes", "company", "employee", "document_type",
            "issue_date", "expiry_date",
        ]

    def clean_documents(self):
        uploads = self.cleaned_data.get("documents") or []
        existing_count = self.instance.lines.count() if self.instance.pk else 0
        if existing_count + len(uploads) > self.MAX_FILES:
            raise forms.ValidationError(f"A bulk upload supports at most {self.MAX_FILES} files.")
        if any(upload.size == 0 or upload.size > self.MAX_FILE_SIZE for upload in uploads):
            raise forms.ValidationError("Each document must be between 1 byte and 10 MB.")
        if sum(upload.size for upload in uploads) > self.MAX_TOTAL_SIZE:
            raise forms.ValidationError("New documents must total 100 MB or less.")
        return uploads

    def clean(self):
        cleaned = super().clean()
        company = cleaned.get("company")
        employee = cleaned.get("employee")
        document_type = cleaned.get("document_type")
        if employee and company and employee.company_id != company.pk:
            self.add_error("employee", "The employee must belong to the selected company.")
        if document_type and company and document_type.company_id != company.pk:
            self.add_error("document_type", "The document type must belong to the selected company.")
        return cleaned

    def _save_upload_lines(self, instance, uploads):
        if not uploads:
            return
        next_sequence = (
            instance.lines.aggregate(maximum=Max("sequence"))["maximum"] or 0
        ) + 1
        rows = []
        for offset, upload in enumerate(uploads):
            upload.seek(0)
            content = upload.read()
            rows.append(EmployeeDocumentBulkUploadLine(
                batch=instance,
                sequence=next_sequence + offset,
                file_data=content,
                file_name=Path(upload.name).name[:255],
                content_type=str(getattr(upload, "content_type", ""))[:120],
                file_size=len(content),
                file_checksum=sha256(content).hexdigest(),
                employee=instance.employee,
                document_type=instance.document_type,
                issue_date=instance.issue_date,
                expiry_date=instance.expiry_date,
            ))
        EmployeeDocumentBulkUploadLine.objects.bulk_create(rows, batch_size=100)
        instance.total_files = instance.lines.count()
        EmployeeDocumentBulkUpload.objects.filter(pk=instance.pk).update(
            total_files=instance.total_files,
            total_rows=instance.total_files,
        )

    def save(self, commit=True):
        instance = super().save(commit=False)
        uploads = list(self.cleaned_data.get("documents") or [])
        if not instance.name:
            instance.name = f"Bulk Documents {timezone.localdate().isoformat()}"
        if commit:
            instance.save()
            self._save_m2m()
            self._save_upload_lines(instance, uploads)
        else:
            django_save_m2m = self.save_m2m

            def save_m2m():
                django_save_m2m()
                self._save_upload_lines(instance, uploads)

            self.save_m2m = save_m2m
        return instance


class LeaveRequestForm(StyledModelForm):
    attachment = forms.FileField(
        required=False,
        help_text="PDF, image, Word, or Excel file; maximum 10 MB.",
    )

    class Meta:
        model = LeaveRequest
        fields = [
            "employee", "leave_type_record", "start_date", "end_date", "portion", "urgent_leave",
            "hour_from", "hour_to", "reason",
        ]

    def clean_leave_type_record(self):
        leave_type = self.cleaned_data["leave_type_record"]
        if not leave_type:
            raise forms.ValidationError("Select a leave type.")
        if not leave_type.active:
            raise forms.ValidationError("Select an active leave type.")
        return leave_type

    def clean_attachment(self):
        attachment = self.cleaned_data.get("attachment")
        if not attachment:
            return attachment
        if Path(attachment.name).suffix.lower() not in {
            ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".doc", ".docx", ".xls", ".xlsx"
        }:
            raise forms.ValidationError("Attachment type is not allowed.")
        if attachment.size == 0:
            raise forms.ValidationError("Attachment must not be empty.")
        return attachment

    def clean(self):
        cleaned = super().clean()
        leave_type = cleaned.get("leave_type_record")
        urgent_leave = cleaned.get("urgent_leave", False)
        if urgent_leave and leave_type and not leave_type.allow_urgent_leave:
            self.add_error("urgent_leave", "Urgent leave is not enabled for this leave type.")
        attachment = cleaned.get("attachment")
        if attachment and leave_type and attachment.size > leave_type.max_file_size_mb * 1024 * 1024 and not urgent_leave:
            self.add_error("attachment", f"Attachment must not exceed {leave_type.max_file_size_mb} MB.")
        if (
            not urgent_leave and leave_type and leave_type.requires_attachment
            and leave_type.attachment_trigger == "always"
            and not (attachment or self.instance.attachment_content)
        ):
            self.add_error("attachment", "Evidence is required for this leave type.")
        if cleaned.get("portion") == LeaveRequest.Portion.HOURS:
            if not leave_type or (
                not cleaned.get("urgent_leave") and not leave_type.allow_hourly_leave
            ):
                self.add_error("portion", "Hourly leave is not enabled for this leave type.")
            if cleaned.get("start_date") != cleaned.get("end_date"):
                self.add_error("end_date", "An hourly leave request must cover one date.")
            if cleaned.get("hour_from") is None or cleaned.get("hour_to") is None:
                self.add_error("hour_from", "Enter the start and end time for hourly leave.")
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.leave_type = self.cleaned_data["leave_type_record"].name
        attachment = self.cleaned_data.get("attachment")
        if attachment:
            instance.attachment_name = Path(attachment.name).name[:255]
            instance.attachment_content_type = (attachment.content_type or "application/octet-stream")[:120]
            attachment.seek(0)
            instance.attachment_content = attachment.read()
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class LeaveAllocationForm(StyledModelForm):
    class Meta:
        model = LeaveAllocation
        fields = ["employee", "leave_type", "year", "allocated_days", "valid_from", "expires_on"]


class LeaveAllocationRequestForm(StyledModelForm):
    attachment = forms.FileField(required=False)

    class Meta:
        model = LeaveAllocationRequest
        fields = [
            "employee", "request_type", "leave_type", "overtime_request", "reason",
            "start_date", "end_date", "half_day",
        ]

    def clean(self):
        cleaned = super().clean()
        attachment = self.cleaned_data.get("attachment")
        leave_type = cleaned.get("leave_type")
        if attachment and leave_type and attachment.size > leave_type.max_file_size_mb * 1024 * 1024:
            self.add_error("attachment", f"Attachment must not exceed {leave_type.max_file_size_mb} MB.")
        required = bool(
            leave_type
            and leave_type.requires_attachment
            and leave_type.attachment_trigger == "always"
        )
        if required and not attachment and not getattr(self.instance, "attachment_content", None):
            self.add_error("attachment", "Evidence is required for this leave type.")
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        attachment = self.cleaned_data.get("attachment")
        if attachment:
            instance.attachment_name = Path(attachment.name).name[:255]
            instance.attachment_content_type = (attachment.content_type or "application/octet-stream")[:120]
            attachment.seek(0)
            instance.attachment_content = attachment.read()
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class LeaveEncashmentForm(StyledModelForm):
    class Meta:
        model = LeaveEncashment
        fields = ["employee", "leave_type", "request_date", "days", "reason"]

    def clean_reason(self):
        reason = self.cleaned_data["reason"].strip()
        if not reason:
            raise forms.ValidationError("Enter a reason for the encashment request.")
        return reason


class RawAttendanceForm(StyledModelForm):
    class Meta:
        model = RawAttendance
        fields = [
            "employee",
            "captured_at",
            "event_type",
            "source",
            "device_identifier",
            "source_event_key",
            "work_location",
            "latitude",
            "longitude",
            "mock_location",
            "face_similarity",
            "note",
            "approval_status",
            "state",
            "processing_started_at",
            "retry_count",
            "last_processed_at",
            "last_error_code",
            "processing_error",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name in (
            "approval_status",
            "state",
            "processing_started_at",
            "retry_count",
            "last_processed_at",
            "last_error_code",
            "processing_error",
        ):
            self.fields[field_name].disabled = True

    def clean(self):
        cleaned = super().clean()
        if self.instance.pk and self.instance.approval_status != RawAttendance.ApprovalStatus.PENDING:
            raise forms.ValidationError("Only a pending raw punch can be edited.")
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        if instance._state.adding:
            # UI-entered punches must pass the same explicit review gate as
            # devices configured with require_approval.
            instance.approval_status = RawAttendance.ApprovalStatus.PENDING
            instance.approval_by = None
            instance.approval_at = None
            instance.rejection_reason = ""
            instance.processed = False
            instance.processing_error = ""
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class AttendanceChangeRequestForm(StyledModelForm):
    class Meta:
        model = AttendanceChangeRequest
        fields = [
            "employee", "attendance_date", "date_end",
            "reason",
        ]
        labels = {
            "attendance_date": "Date From",
            "date_end": "Date To",
            "reason": "Request Reason",
        }

    def clean(self):
        cleaned = super().clean()
        start_date = cleaned.get("attendance_date")
        end_date = cleaned.get("date_end") or start_date
        if start_date and end_date and end_date < start_date:
            self.add_error("date_end", "End date must be on or after the start date.")
        if start_date and end_date and (end_date - start_date).days > 31:
            self.add_error("date_end", "One correction request can cover at most 32 calendar days.")
        today = timezone.localdate()
        if start_date and start_date > today:
            self.add_error("attendance_date", "Date From cannot be in the future.")
        if end_date and end_date > today:
            self.add_error("date_end", "Date To cannot be in the future.")
        employee = cleaned.get("employee")
        if employee and start_date:
            past_limit = (
                HRSetting.objects.filter(company_id=employee.company_id)
                .values_list("attendance_change_past_date_limit", flat=True)
                .first()
                or 0
            )
            if past_limit and start_date < today - timedelta(days=past_limit):
                self.add_error(
                    "attendance_date",
                    f"Date From cannot be older than {past_limit} day(s) from today.",
                )
        return cleaned


class AttendanceChangeRequestLineForm(StyledModelForm):
    attachment = forms.FileField(
        required=False,
        help_text="PDF, image, Word, or Excel file; maximum 10 MB.",
    )

    class Meta:
        model = AttendanceChangeRequestLine
        fields = [
            "request",
            "attendance_date",
            "requested_check_in",
            "requested_check_out",
            "line_reason",
        ]
        labels = {
            "attendance_date": "Date",
            "requested_check_in": "Correction In",
            "requested_check_out": "Correction Out",
            "line_reason": "Reason",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["request"].queryset = self.fields["request"].queryset.filter(status="draft")
        self.fields["line_reason"].required = True
        if self.instance.pk:
            self.fields["request"].disabled = True
            self.fields["attendance_date"].disabled = True
        if self.instance.attachment_name:
            self.fields["attachment"].help_text = (
                f"Current evidence: {self.instance.attachment_name}. Upload a file to replace it."
            )

    def clean(self):
        cleaned = super().clean()
        request = cleaned.get("request")
        if self.instance.pk and request and request.pk != self.instance.request_id:
            self.add_error("request", "The parent request cannot be changed after this line is created.")
        if cleaned.get("requested_check_in") is None and cleaned.get("requested_check_out") is None:
            self.add_error("requested_check_in", "Enter Correction In or Correction Out.")
        attachment = cleaned.get("attachment")
        if attachment:
            allowed_extensions = {
                ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp",
                ".doc", ".docx", ".xls", ".xlsx",
            }
            if Path(attachment.name).suffix.lower() not in allowed_extensions:
                self.add_error("attachment", "Attachment type is not allowed.")
            if attachment.size == 0:
                self.add_error("attachment", "Attachment cannot be empty.")
            if attachment.size > 10 * 1024 * 1024:
                self.add_error("attachment", "Attachment cannot exceed 10 MB.")
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        attachment = self.cleaned_data.get("attachment")
        if attachment:
            instance.attachment_name = Path(attachment.name).name[:255]
            instance.attachment_content_type = (
                attachment.content_type or "application/octet-stream"
            )[:120]
            attachment.seek(0)
            instance.attachment_content = attachment.read()
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class EmploymentContractForm(StyledModelForm):
    class Meta:
        model = EmploymentContract
        fields = [
            "employee",
            "number",
            "contract_type",
            "contract_type_record",
            "department",
            "job_position",
            "branch",
            "manager",
            "work_location",
            "start_date",
            "end_date",
            "currency",
            "salary_package",
            "pesangon_package",
            "base_salary",
            "daily_wage",
            "hourly_wage",
            "arrears_date",
            "promotion_date",
            "schedule_pay",
            "letter_template",
            "previous_contract",
            "career_transition_request",
            "notes",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["number"].required = False
        self.fields["number"].help_text = "Leave blank to allocate the next company/year contract number."
        self.fields["currency"].required = False
        self.fields["currency"].help_text = "Defaults to the employee company currency."
        selected_employee_id = self.instance.employee_id if self.instance and self.instance.pk else None
        unavailable_employee_ids = EmploymentContract.objects.filter(
            status__in=[
                EmploymentContract.Status.DRAFT,
                EmploymentContract.Status.SUBMITTED,
                EmploymentContract.Status.ACTIVE,
            ]
        ).exclude(pk=self.instance.pk).values_list("employee_id", flat=True)
        employee_queryset = self.fields["employee"].queryset.exclude(pk__in=unavailable_employee_ids)
        if selected_employee_id:
            employee_queryset = self.fields["employee"].queryset.filter(
                Q(pk=selected_employee_id) | ~Q(pk__in=unavailable_employee_ids)
            )
        self.fields["employee"].queryset = employee_queryset

    def clean(self):
        cleaned = super().clean()
        employee = cleaned.get("employee")
        if employee:
            self.instance.employee = employee
            self.instance.company = employee.company
            self.instance.department = cleaned.get("department") or employee.department_record
            self.instance.job_position = cleaned.get("job_position") or employee.job_position
            self.instance.branch = cleaned.get("branch") or employee.branch
            self.instance.manager = cleaned.get("manager") or employee.supervisor
            self.instance.work_location = cleaned.get("work_location") or employee.work_location
            self.instance.currency = cleaned.get("currency") or employee.company.currency
            grade = employee.grade
            if grade and grade.maximum_salary is not None and not cleaned.get("base_salary"):
                cleaned["base_salary"] = grade.maximum_salary
                self.instance.base_salary = grade.maximum_salary
        salary_package = cleaned.get("salary_package")
        if salary_package and cleaned.get("base_salary") == 0:
            cleaned["base_salary"] = salary_package.base_salary
            self.instance.base_salary = salary_package.base_salary
        return cleaned


class ContractAllowanceForm(StyledModelForm):
    change_reason = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Required when adding a new effective allowance version to an active contract.",
    )

    class Meta:
        model = ContractAllowance
        fields = ["contract", "component", "amount", "effective_date", "end_date", "active"]

    def clean(self):
        cleaned = super().clean()
        contract = cleaned.get("contract") or (
            self.instance.contract if self.instance and self.instance.contract_id else None
        )
        reason = (cleaned.get("change_reason") or "").strip()
        if contract and contract.status == EmploymentContract.Status.ACTIVE:
            if self.instance.pk:
                raise forms.ValidationError(
                    "Active-contract allowance versions are immutable. Add a new allowance version instead."
                )
            if not cleaned.get("active"):
                self.add_error("active", "A new active-contract allowance version must be active.")
            if len(reason) < 8:
                self.add_error("change_reason", "Enter a concrete change reason of at least 8 characters.")
        cleaned["change_reason"] = reason
        return cleaned


class ContractAllowanceWorkspaceForm(ContractAllowanceForm):
    """Allowance entry scoped by the Contract workspace instead of a free FK."""

    class Meta(ContractAllowanceForm.Meta):
        fields = ["component", "amount", "effective_date", "end_date", "active"]


class ContractOvertimeComponentForm(StyledModelForm):
    class Meta:
        model = ContractOvertimeComponent
        fields = [
            "component", "source_amount", "status", "rate_basis", "rate_multiplier",
            "effective_date", "end_date", "active", "notes",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name in ("source_amount", "status", "rate_basis"):
            self.fields[field_name].required = False
        self.fields["source_amount"].help_text = (
            "Defaults to the selected salary component amount."
        )

    def clean(self):
        cleaned = super().clean()
        component = cleaned.get("component")
        if component:
            self.instance.source_type = ContractOvertimeComponent.SourceType.MANUAL
            self.instance.component_key = ""
            self.instance.code = component.code
            self.instance.name = component.name
            if cleaned.get("source_amount") in (None, 0):
                cleaned["source_amount"] = component.default_amount
                self.instance.source_amount = component.default_amount
        if not cleaned.get("status"):
            cleaned["status"] = ContractOvertimeComponent.Status.NOT_INCLUDED
            self.instance.status = ContractOvertimeComponent.Status.NOT_INCLUDED
        if not cleaned.get("rate_basis"):
            cleaned["rate_basis"] = ContractOvertimeComponent.RateBasis.MONTHLY
            self.instance.rate_basis = ContractOvertimeComponent.RateBasis.MONTHLY
        return cleaned


class ContractAttachmentForm(StyledModelForm):
    attachment = forms.FileField(
        required=False,
        help_text="PDF, image, Word, or Excel file; maximum 10 MB. Alternatively, add an external document URL.",
    )

    class Meta:
        model = ContractAttachment
        fields = ["title", "category", "file_url", "issued_date", "expiry_date", "verified", "notes"]

    def clean(self):
        cleaned = super().clean()
        attachment = cleaned.get("attachment")
        file_url = (cleaned.get("file_url") or "").strip()
        if attachment and file_url:
            self.add_error("file_url", "Use either an upload or an external URL, not both.")
        if not attachment and not file_url:
            self.add_error("attachment", "Upload a file or provide an external document URL.")
        if attachment:
            allowed_extensions = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".doc", ".docx", ".xls", ".xlsx"}
            extension = Path(attachment.name).suffix.lower()
            if extension not in allowed_extensions:
                self.add_error("attachment", "Attachment type is not allowed.")
            if attachment.size == 0:
                self.add_error("attachment", "Attachment cannot be empty.")
            if attachment.size > 10 * 1024 * 1024:
                self.add_error("attachment", "Attachment cannot exceed 10 MB.")
            if not self.errors.get("attachment"):
                self.instance.attachment_name = Path(attachment.name).name[:255]
                self.instance.attachment_content_type = (attachment.content_type or "application/octet-stream")[:120]
                attachment.seek(0)
                self.instance.attachment_content = attachment.read()
        return cleaned


class CareerTransitionRequestForm(StyledModelForm):
    class Meta:
        model = CareerTransitionRequest
        fields = [
            "employee",
            "number",
            "transition_type",
            "effective_date",
            "target_branch",
            "target_department",
            "target_job_position",
            "target_supervisor",
            "reason",
        ]

    def clean(self):
        cleaned = super().clean()
        employee = cleaned.get("employee")
        if employee:
            self.instance.current_position = employee.position
            target_job = cleaned.get("target_job_position")
            self.instance.new_position = target_job.name if target_job else employee.position
        return cleaned


class EmployeeChangeRequestForm(StyledModelForm):
    attachment = forms.FileField(
        required=False,
        help_text="PDF, image, Word, or Excel file; maximum 10 MB.",
    )

    field_name = forms.ChoiceField(
        choices=[("", "Relationship details only"), *CHANGE_REQUEST_FIELDS.items()],
        required=False,
    )

    class Meta:
        model = EmployeeChangeRequest
        fields = ["employee", "field_name", "current_value", "requested_value", "effective_date", "reason"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["current_value"].disabled = True
        self.fields["current_value"].help_text = "Captured from the selected employee when this draft is saved."
        self.fields["requested_value"].required = False
        if self.instance and self.instance.attachment_name:
            self.fields["attachment"].help_text = (
                f"Current evidence: {self.instance.attachment_name}. Upload a file to replace it."
            )

    def clean(self):
        cleaned = super().clean()
        employee = cleaned.get("employee")
        field_name = cleaned.get("field_name")
        if self.instance.pk and employee and employee.pk != self.instance.employee_id:
            self.add_error("employee", "The employee cannot be changed after the request is created.")
        if employee is not None and field_name in CHANGE_REQUEST_FIELDS:
            current_value = serialize_employee_value(getattr(employee, field_name))
            cleaned["current_value"] = current_value
            if "requested_value" in cleaned:
                try:
                    requested = clean_requested_value(employee, field_name, cleaned["requested_value"])
                except forms.ValidationError as exc:
                    self.add_error("requested_value", exc)
                else:
                    if serialize_employee_value(requested) == current_value:
                        self.add_error("requested_value", "Enter a value different from the employee profile.")
        elif not field_name:
            cleaned["current_value"] = ""
            cleaned["requested_value"] = ""
        attachment = cleaned.get("attachment")
        if attachment:
            allowed_extensions = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".doc", ".docx", ".xls", ".xlsx"}
            extension = Path(attachment.name).suffix.lower()
            if extension not in allowed_extensions:
                self.add_error("attachment", "Attachment type is not allowed.")
            if attachment.size == 0:
                self.add_error("attachment", "Attachment cannot be empty.")
            if attachment.size > 10 * 1024 * 1024:
                self.add_error("attachment", "Attachment cannot exceed 10 MB.")
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        attachment = self.cleaned_data.get("attachment")
        if attachment:
            instance.attachment_name = Path(attachment.name).name[:255]
            instance.attachment_content_type = (attachment.content_type or "application/octet-stream")[:120]
            attachment.seek(0)
            instance.attachment_content = attachment.read()
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class EmployeeChangeRequestLineForm(StyledModelForm):
    field_name = forms.ChoiceField(choices=list(CHANGE_REQUEST_FIELDS.items()))

    class Meta:
        model = EmployeeChangeRequestLine
        fields = ["request", "field_name", "current_value", "requested_value"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["current_value"].disabled = True
        self.fields["requested_value"].required = False
        self.fields["request"].queryset = self.fields["request"].queryset.filter(status="draft")

    def clean(self):
        cleaned = super().clean()
        request = cleaned.get("request")
        field_name = cleaned.get("field_name")
        if request and field_name in CHANGE_REQUEST_FIELDS:
            if field_name == request.field_name:
                self.add_error("field_name", "This field is already the primary request change.")
            current_value = serialize_employee_value(getattr(request.employee, field_name))
            cleaned["current_value"] = current_value
            if "requested_value" in cleaned:
                try:
                    requested = clean_requested_value(request.employee, field_name, cleaned["requested_value"])
                except forms.ValidationError as exc:
                    self.add_error("requested_value", exc)
                else:
                    if serialize_employee_value(requested) == current_value:
                        self.add_error("requested_value", "Enter a value different from the employee profile.")
        return cleaned


class TrainingConductForm(StyledModelForm):
    class Meta:
        model = TrainingConduct
        fields = [
            "company",
            "name",
            "training_type",
            "training_source",
            "course",
            "program",
            "pic",
            "location",
            "use_minimum_participant",
            "minimum_participants",
            "use_maximum_participant",
            "maximum_participants",
            "active",
        ]
        labels = {
            "name": "Conduct Name",
            "course": "Training Course",
            "program": "Training Program",
            "pic": "PIC",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["company"].required = True
        self.fields["name"].required = True
        self.fields["pic"].required = True
        self.fields["training_type"].widget = forms.RadioSelect(
            choices=TrainingConduct.TrainingType.choices,
            attrs={"class": "conduct-type-options"},
        )

    def clean(self):
        cleaned = super().clean()
        source = cleaned.get("training_source")
        if source == TrainingConduct.TrainingSource.COURSE:
            cleaned["program"] = None
            if not cleaned.get("course"):
                self.add_error("course", "Select a Training Course.")
        elif source == TrainingConduct.TrainingSource.PROGRAM:
            cleaned["course"] = None
            if not cleaned.get("program"):
                self.add_error("program", "Select a Training Program.")
        return cleaned


class TrainingConductScheduleForm(StyledModelForm):
    class Meta:
        model = TrainingConductSchedule
        fields = ["sequence", "course", "trainer", "notes", "start_date", "end_date", "start_time", "end_time"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "start_time": forms.TimeInput(attrs={"type": "time"}),
            "end_time": forms.TimeInput(attrs={"type": "time"}),
        }


class TrainingConductParticipantForm(StyledModelForm):
    class Meta:
        model = TrainingConductParticipant
        fields = ["employee", "status", "notes"]
