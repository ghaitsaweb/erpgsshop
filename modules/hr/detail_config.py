"""CRUD registry for detailed HR PRD records not covered by the base screens."""

from django.db import models

from . import models as hr_models
from .attendance_integrity import transition_attendance_integrity_case
from .document_bulk_upload import (
    apply_employee_document_bulk_upload,
    process_employee_document_bulk_upload,
)
from .document_dashboard import employee_document_create_initial, employee_document_dashboard
from .document_lifecycle import transition_employee_document
from .document_notifications import send_manual_document_expiry_reminder
from .disciplinary_views import disciplinary_create, disciplinary_workspace
from .contracts import transition_employment_contract
from .lifecycle_checklists import complete_lifecycle_task, transition_lifecycle_process
from .contract_views import (
    contract_attachment_download,
    contract_create,
    contract_workspace,
    create_contract_allowance_from_form,
)
from .forms import (
    AttendanceChangeRequestLineForm,
    ContractAllowanceForm,
    DisciplinaryStageForm,
    EmployeeChangeRequestLineForm,
    EmployeeDocumentBulkUploadForm,
    EmployeeDocumentForm,
    EmployeeDisciplinaryForm,
    EmploymentContractForm,
)


ENTITY_MODELS = {
    "employee-disciplinary": hr_models.EmployeeDisciplinary,
    "disciplinary-stages": hr_models.DisciplinaryStage,
    "contracts": hr_models.EmploymentContract,
    "employee-grades": hr_models.EmployeeGrade,
    "contract-types": hr_models.ContractType,
    "contract-allowances": hr_models.ContractAllowance,
    "contract-letter-templates": hr_models.ContractLetterTemplate,
    "contract-letters": hr_models.ContractLetter,
    "employee-documents": hr_models.EmployeeDocument,
    "document-types": hr_models.DocumentType,
    "employee-checklists": hr_models.EmployeeChecklist,
    "employee-onboarding": hr_models.EmployeeOnboarding,
    "employee-offboarding": hr_models.EmployeeOffboarding,
    "employee-lifecycle-tasks": hr_models.EmployeeLifecycleTask,
    "employee-change-request-lines": hr_models.EmployeeChangeRequestLine,
    "employee-change-request-history": hr_models.EmployeeChangeRequestHistory,
    "employee-change-relation-history": hr_models.EmployeeChangeRelationHistory,
    "employee-address-changes": hr_models.EmployeeAddressChange,
    "employee-emergency-contact-changes": hr_models.EmployeeEmergencyContactChange,
    "employee-bank-account-changes": hr_models.EmployeeBankAccountChange,
    "employee-dependent-changes": hr_models.EmployeeDependentChange,
    "employee-education-changes": hr_models.EmployeeEducationChange,
    "employee-emergency-contacts": hr_models.EmployeeEmergencyContact,
    "employee-bank-accounts": hr_models.EmployeeBankAccount,
    "employee-dependents": hr_models.EmployeeDependent,
    "employee-education": hr_models.EmployeeEducation,
    "employee-id-card-templates": hr_models.EmployeeIDCardTemplate,
    "employee-id-cards": hr_models.EmployeeIDCard,
    "multiple-job-assignments": hr_models.MultipleJobAssignment,
    "organization-configurations": hr_models.OrganizationConfiguration,
    "hr-announcements": hr_models.HRAnnouncement,
    "contract-allowance-history": hr_models.ContractAllowanceHistory,
    "employee-document-bulk-uploads": hr_models.EmployeeDocumentBulkUpload,
    "employee-document-bulk-upload-lines": hr_models.EmployeeDocumentBulkUploadLine,
    "employee-document-history": hr_models.EmployeeDocumentHistory,
    "attendance-recompute-transactions": hr_models.AttendanceRecomputeTransaction,
    "attendance-change-request-lines": hr_models.AttendanceChangeRequestLine,
    "attendance-calculations": hr_models.AttendanceCalculation,
    "attendance-status-definitions": hr_models.AttendanceStatusDefinition,
    "attendance-formula-rules": hr_models.AttendanceFormulaRule,
    "attendance-status-lines": hr_models.AttendanceStatusLine,
    "attendance-integrity-cases": hr_models.AttendanceIntegrityCase,
    "leave-bulk-operations": hr_models.LeaveBulkOperation,
    "payroll-disbursements": hr_models.PayrollDisbursement,
    "payroll-disbursement-lines": hr_models.PayrollDisbursementLine,
    "payroll-accounting-events": hr_models.PayrollAccountingEvent,
    "employee-loan-offers": hr_models.EmployeeLoanOffer,
    "career-transition-change-history": hr_models.CareerTransitionChangeHistory,
    "training-categories": hr_models.TrainingCategory,
    "face-recognition-profiles": hr_models.FaceRecognitionProfile,
    "expense-product-categories": hr_models.ExpenseProductCategory,
    "hr-workflow-audits": hr_models.HRWorkflowAudit,
}

APPROVAL_WORKFLOW = {
    "submit": {"label": "Submit", "from": ["draft"], "to": "submitted", "primary": True},
    "approve": {"label": "Approve", "from": ["submitted"], "to": "approved", "primary": True},
    "reject": {"label": "Reject", "from": ["submitted"], "to": "rejected"},
    "cancel": {"label": "Cancel", "from": ["draft", "submitted"], "to": "cancelled"},
}


def _build_config(entity, model):
    fields = [
        field
        for field in model._meta.concrete_fields
        if field.editable and not field.auto_created and field.name not in {"id", "created_at", "updated_at"}
    ]
    display_fields = [field for field in fields if not isinstance(field, (models.TextField, models.JSONField))][:5]
    status_field = next((field for field in fields if field.name == "status"), None)
    if status_field and status_field not in display_fields:
        display_fields.append(status_field)
    config = {
        "model": model,
        "title": entity.replace("-", " ").title(),
        "singular": str(model._meta.verbose_name).title(),
        "columns": [(field.name, str(field.verbose_name).title()) for field in display_fields],
        "search": [
            field.name
            for field in fields
            if isinstance(field, (models.CharField, models.TextField, models.EmailField, models.URLField))
        ],
        "form_fields": [field.name for field in fields],
        "select_related": [field.name for field in fields if field.many_to_one or field.one_to_one],
    }
    if entity == "leave-bulk-operations":
        config["workflow"] = APPROVAL_WORKFLOW
        config["form_fields"] = [field for field in config["form_fields"] if field != "status"]
    if entity in {
        "employee-change-request-history",
        "employee-change-relation-history",
        "contract-allowance-history",
        "employee-document-history",
        "hr-workflow-audits",
        "payroll-accounting-events",
        "payroll-disbursement-lines",
        "attendance-calculations",
        "attendance-status-lines",
    }:
        config.update({"creatable": False, "editable": False, "deletable": False})
    return config


def _lifecycle_detail_context(_request, instance):
    preview_rows = list(
        instance.checklist_tasks.select_related("evidence_document").order_by("sequence", "pk")[:51]
    )
    return {
        "lifecycle_tasks_preview": preview_rows[:50],
        "lifecycle_tasks_has_more": len(preview_rows) > 50,
    }


HR_DETAIL_ENTITY_CONFIG = {entity: _build_config(entity, model) for entity, model in ENTITY_MODELS.items()}

HR_DETAIL_ENTITY_CONFIG["employee-disciplinary"].update({
    "title": "Employee Disciplinary",
    "singular": "Disciplinary Case",
    "columns": [
        ("reference", "Disciplinary Number"),
        ("employee", "Employee"),
        ("stage", "Stage"),
        ("incident_date", "Disciplined Date"),
        ("expiry_date", "Valid Until"),
        ("status", "State"),
    ],
    "search": [
        "reference", "employee__employee_id", "employee__name",
        "stage__code", "stage__name", "violation",
    ],
    "form": EmployeeDisciplinaryForm,
    "select_related": [
        "company", "employee", "employee__department_record",
        "employee__job_position", "stage", "cancelled_by", "superseded_by",
    ],
    "create_handler": disciplinary_create,
    "edit_handler": disciplinary_workspace,
    "delete_blocker": lambda instance: (
        "Only a Draft disciplinary case can be deleted."
        if instance.status != hr_models.EmployeeDisciplinary.Status.DRAFT else ""
    ),
})

HR_DETAIL_ENTITY_CONFIG["disciplinary-stages"].update({
    "title": "Disciplinary Stages",
    "singular": "Disciplinary Stage",
    "columns": [
        ("code", "Code"), ("name", "Stage"),
        ("sequence", "Level"), ("validity_months", "Valid For Months"),
        ("send_email", "Email"), ("active", "Active"),
    ],
    "search": ["code", "name", "letter_content"],
    "form": DisciplinaryStageForm,
    "select_related": ["company"],
})

HR_DETAIL_ENTITY_CONFIG["contracts"].update({
    "title": "Employment Contracts",
    "singular": "Employment Contract",
    "columns": [
        ("number", "Number"), ("employee", "Employee"),
        ("contract_type_record", "Contract Type"), ("branch", "Branch"),
        ("start_date", "Start"), ("end_date", "End"), ("status", "Status"),
    ],
    "search": ["number", "employee__employee_id", "employee__name", "contract_type_record__name"],
    "form": EmploymentContractForm,
    "select_related": [
        "company", "employee", "contract_type_record", "department", "job_position",
        "branch", "manager", "work_location", "salary_package", "pesangon_package",
        "letter_template", "previous_contract", "career_transition_request",
    ],
    "create_handler": contract_create,
    "edit_handler": contract_workspace,
    "attachment_download_handler": contract_attachment_download,
    "workflow": {
        "submit": {
            "label": "Submit for Approval",
            "from": [hr_models.EmploymentContract.Status.DRAFT],
            "to": hr_models.EmploymentContract.Status.SUBMITTED,
            "primary": True,
            "handler": lambda instance, actor: transition_employment_contract(instance, "submit", actor),
        },
        "approve": {
            "label": "Approve & Set Running",
            "from": [hr_models.EmploymentContract.Status.SUBMITTED],
            "to": hr_models.EmploymentContract.Status.ACTIVE,
            "primary": True,
            "handler": lambda instance, actor: transition_employment_contract(instance, "activate", actor),
        },
        "reject": {
            "label": "Reject",
            "from": [hr_models.EmploymentContract.Status.SUBMITTED],
            "to": hr_models.EmploymentContract.Status.REJECTED,
            "handler": lambda instance, actor: transition_employment_contract(instance, "reject", actor),
        },
        "cancel": {
            "label": "Cancel",
            "from": [hr_models.EmploymentContract.Status.DRAFT, hr_models.EmploymentContract.Status.SUBMITTED],
            "to": hr_models.EmploymentContract.Status.CANCELLED,
            "handler": lambda instance, actor: transition_employment_contract(instance, "cancel", actor),
        },
        "reset": {
            "label": "Reset to New",
            "from": [hr_models.EmploymentContract.Status.REJECTED, hr_models.EmploymentContract.Status.CANCELLED],
            "to": hr_models.EmploymentContract.Status.DRAFT,
            "handler": lambda instance, actor: transition_employment_contract(instance, "reset", actor),
        },
        "expire": {
            "label": "Expire",
            "from": [hr_models.EmploymentContract.Status.ACTIVE],
            "to": hr_models.EmploymentContract.Status.EXPIRED,
            "handler": lambda instance, actor: transition_employment_contract(instance, "expire", actor),
        },
        "terminate": {
            "label": "Terminate",
            "from": [hr_models.EmploymentContract.Status.ACTIVE],
            "to": hr_models.EmploymentContract.Status.TERMINATED,
            "handler": lambda instance, actor: transition_employment_contract(instance, "terminate", actor),
        },
    },
    "workflow_locked_statuses": {
        hr_models.EmploymentContract.Status.SUBMITTED,
        hr_models.EmploymentContract.Status.EXPIRED,
        hr_models.EmploymentContract.Status.REJECTED,
        hr_models.EmploymentContract.Status.CANCELLED,
        hr_models.EmploymentContract.Status.TERMINATED,
    },
    "delete_blocker": lambda instance: (
        "Only a New contract can be deleted."
        if instance.status != hr_models.EmploymentContract.Status.DRAFT else ""
    ),
})

HR_DETAIL_ENTITY_CONFIG["employee-grades"].update({
    "title": "Employee Grades",
    "singular": "Employee Grade",
    "columns": [
        ("code", "Code"), ("name", "Grade"), ("company", "Company"),
        ("rank", "Rank"), ("minimum_salary", "Minimum Salary"),
        ("maximum_salary", "Maximum Salary"), ("active", "Active"),
    ],
    "search": ["code", "name"],
    "form_fields": ["company", "code", "name", "rank", "minimum_salary", "maximum_salary", "active"],
    "select_related": ["company"],
})

HR_DETAIL_ENTITY_CONFIG["contract-types"].update({
    "title": "Contract Types",
    "singular": "Contract Type",
    "columns": [
        ("code", "Code"), ("name", "Type"), ("company", "Company"),
        ("default_duration_months", "Duration Months"), ("renewable", "Renewable"), ("active", "Active"),
    ],
    "search": ["code", "name"],
    "form_fields": ["company", "code", "name", "default_duration_months", "renewable", "active"],
    "select_related": ["company"],
})

HR_DETAIL_ENTITY_CONFIG["contract-allowances"].update({
    "title": "Contract Allowances",
    "singular": "Contract Allowance",
    "columns": [
        ("contract", "Contract"), ("component", "Component"), ("amount", "Amount"),
        ("effective_date", "Effective"), ("end_date", "Ends"), ("active", "Active"),
    ],
    "search": ["contract__number", "contract__employee__name", "component__name"],
    "form": ContractAllowanceForm,
    "select_related": ["contract", "contract__employee", "component"],
    "deletable": False,
    "create_form_handler": create_contract_allowance_from_form,
    "create_success_message": "Contract allowance version created and overtime components synchronized.",
    "edit_locked": lambda instance: instance.contract.status == hr_models.EmploymentContract.Status.ACTIVE,
})

HR_DETAIL_ENTITY_CONFIG["contract-letter-templates"].update({
    "title": "Contract Letter Templates",
    "singular": "Contract Letter Template",
    "columns": [
        ("code", "Code"), ("name", "Template"), ("company", "Company"),
        ("letter_type", "Letter Type"), ("active", "Active"),
    ],
    "search": ["code", "name", "letter_type", "content"],
    "form_fields": ["company", "code", "name", "letter_type", "content", "active"],
    "select_related": ["company"],
})

HR_DETAIL_ENTITY_CONFIG["contract-letters"].update({
    "title": "Contract Letters",
    "singular": "Contract Letter",
    "columns": [
        ("letter_number", "Letter Number"), ("contract", "Contract"),
        ("letter_type", "Type"), ("issued_date", "Issued Date"),
    ],
    "search": ["letter_number", "contract__number", "contract__employee__name", "letter_type"],
    "select_related": ["contract", "contract__employee", "template", "generated_by"],
    "creatable": False,
    "editable": False,
    "deletable": False,
})

HR_DETAIL_ENTITY_CONFIG["employee-documents"].update({
    "title": "Employee Documents",
    "singular": "Employee Document",
    "columns": [
        ("document_code", "Document Code"), ("name", "Document Name"),
        ("employee", "Employee"), ("document_type", "Document Type"),
        ("expiry_date", "Expiry"), ("document_status", "Validity"),
        ("compliance_status", "Compliance"), ("status", "State"),
    ],
    "search": [
        "document_code", "name", "employee__employee_id", "employee__name",
        "document_type__name", "document_number",
    ],
    "form": EmployeeDocumentForm,
    "collection_handler": employee_document_dashboard,
    "create_initial": employee_document_create_initial,
    "defer": ["attachment_content"],
    "select_related": [
        "company", "employee", "document_type", "department",
        "job_position", "parent_document", "replaced_by",
    ],
    "workflow": {
        "archive": {
            "label": "Archive Document",
            "from": ["draft", "active", "expired", "replaced"],
            "to": "archived",
            "handler": lambda instance, actor: transition_employee_document(instance, "archive", actor),
        },
        "unarchive": {
            "label": "Restore Document",
            "from": ["archived"],
            "to": "active",
            "handler": lambda instance, actor: transition_employee_document(instance, "unarchive", actor),
        },
        "send-reminder": {
            "label": "Send Expiry Reminder",
            "from": [hr_models.EmployeeDocument.Status.ACTIVE],
            "to": hr_models.EmployeeDocument.Status.ACTIVE,
            "handler": send_manual_document_expiry_reminder,
            "available": lambda instance: (
                instance.document_status == hr_models.EmployeeDocument.DocumentStatus.EXPIRING
            ),
        },
    },
    "workflow_locked_statuses": {"replaced", "archived"},
    "deletable": True,
    "delete_blocker": lambda instance: (
        "Active employee documents cannot be deleted. Archive the document first."
        if instance.status == hr_models.EmployeeDocument.Status.ACTIVE else ""
    ),
})

HR_DETAIL_ENTITY_CONFIG["document-types"].update({
    "title": "Document Types",
    "singular": "Document Type",
    "columns": [
        ("code", "Code"), ("name", "Document Type"), ("category", "Category"),
        ("mandatory", "Mandatory"), ("has_expiry", "Has Expiry"),
        ("expiry_notification_days", "Notify Before"),
        ("notify_frequency", "Frequency"), ("active", "Active"),
    ],
    "search": ["code", "name", "category"],
    "form_fields": [
        "company", "code", "name", "category", "mandatory", "has_expiry",
        "expiry_notification_days", "notify_frequency", "notify_employee",
        "notify_manager", "notified_employees", "allow_multiple_versions", "active",
    ],
    "select_related": ["company"],
})

HR_DETAIL_ENTITY_CONFIG["employee-checklists"].update({
    "title": "Employee Checklists",
    "singular": "Employee Checklist",
    "columns": [
        ("name", "Checklist"), ("lifecycle", "Lifecycle"),
        ("responsible_role", "Responsible Role"), ("sequence", "Sequence"),
        ("active", "Active"),
    ],
    "search": ["name", "description", "responsible_role"],
    "form_fields": [
        "company", "name", "lifecycle", "description", "responsible_role",
        "sequence", "requires_evidence", "active",
    ],
    "select_related": ["company"],
})

HR_DETAIL_ENTITY_CONFIG["employee-onboarding"].update({
    "title": "Employee Onboarding",
    "singular": "Onboarding Process",
    "columns": [
        ("employee", "Employee"), ("start_date", "Start Date"),
        ("owner", "Owner"), ("progress", "Progress %"), ("status", "Status"),
    ],
    "search": ["employee__employee_id", "employee__name", "owner__username"],
    "form_fields": ["employee", "start_date", "owner", "notes"],
    "select_related": ["employee", "owner"],
    "workflow": {
        "submit": {
            "label": "Start Onboarding", "from": ["draft", "submitted"],
            "to": "submitted", "primary": True,
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "submit", actor),
        },
        "complete": {
            "label": "Complete Onboarding", "from": ["submitted"], "to": "approved",
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "complete", actor),
        },
        "cancel": {
            "label": "Cancel", "from": ["draft", "submitted"], "to": "cancelled",
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "cancel", actor),
        },
    },
    "workflow_locked_statuses": {"submitted", "approved", "rejected", "cancelled"},
    "deletable": False,
    "detail_context": _lifecycle_detail_context,
})

HR_DETAIL_ENTITY_CONFIG["employee-offboarding"].update({
    "title": "Employee Offboarding",
    "singular": "Offboarding Process",
    "columns": [
        ("employee", "Employee"), ("last_working_date", "Last Working Date"),
        ("owner", "Owner"), ("progress", "Progress %"), ("status", "Status"),
    ],
    "search": ["employee__employee_id", "employee__name", "owner__username", "reason"],
    "form_fields": ["employee", "last_working_date", "owner", "reason", "notes"],
    "select_related": ["employee", "owner"],
    "workflow": {
        "submit": {
            "label": "Start Offboarding", "from": ["draft", "submitted"],
            "to": "submitted", "primary": True,
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "submit", actor),
        },
        "complete": {
            "label": "Complete Offboarding", "from": ["submitted"], "to": "approved",
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "complete", actor),
        },
        "cancel": {
            "label": "Cancel", "from": ["draft", "submitted"], "to": "cancelled",
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "cancel", actor),
        },
    },
    "workflow_locked_statuses": {"submitted", "approved", "rejected", "cancelled"},
    "deletable": False,
    "detail_context": _lifecycle_detail_context,
})

HR_DETAIL_ENTITY_CONFIG["employee-document-bulk-uploads"].update({
    "title": "Bulk Upload Documents",
    "singular": "Bulk Upload Document",
    "columns": [
        ("name", "Batch"), ("status", "State"), ("total_files", "Files"),
        ("ready_count", "Ready"), ("missing_count", "Missing"),
        ("duplicate_count", "Duplicate"), ("invalid_count", "Invalid"),
        ("imported_count", "Imported"),
    ],
    "search": ["name", "notes"],
    "form": EmployeeDocumentBulkUploadForm,
    "select_related": ["company", "employee", "document_type", "processed_by"],
    "workflow_locked_statuses": {hr_models.EmployeeDocumentBulkUpload.Status.DONE},
    "workflow": {
        "process-files": {
            "label": "Process Files",
            "from": [hr_models.EmployeeDocumentBulkUpload.Status.DRAFT],
            "to": hr_models.EmployeeDocumentBulkUpload.Status.PROCESSED,
            "primary": True,
            "handler": process_employee_document_bulk_upload,
        },
        "apply-documents": {
            "label": "Apply Documents",
            "from": [hr_models.EmployeeDocumentBulkUpload.Status.PROCESSED],
            "to": hr_models.EmployeeDocumentBulkUpload.Status.DONE,
            "primary": True,
            "handler": apply_employee_document_bulk_upload,
        },
    },
    "delete_blocker": lambda instance: (
        "Bulk Upload Document can only be deleted while it is in Draft status."
        if instance.status != hr_models.EmployeeDocumentBulkUpload.Status.DRAFT else ""
    ),
})

HR_DETAIL_ENTITY_CONFIG["employee-document-bulk-upload-lines"].update({
    "title": "Bulk Upload Document Lines",
    "singular": "Bulk Upload Document Line",
    "columns": [
        ("batch", "Batch"), ("sequence", "Sequence"), ("file_name", "File"),
        ("employee", "Employee"), ("document_type", "Document Type"),
        ("status", "Status"), ("status_message", "Message"),
    ],
    "search": ["file_name", "status_message", "employee__name", "document_type__name"],
    "form_fields": ["employee", "document_type", "issue_date", "expiry_date"],
    "select_related": ["batch", "employee", "document_type", "existing_document", "imported_document"],
    "creatable": False,
    "delete_blocker": lambda instance: (
        "Completed bulk upload lines cannot be deleted."
        if instance.batch.status == hr_models.EmployeeDocumentBulkUpload.Status.DONE else ""
    ),
})

HR_DETAIL_ENTITY_CONFIG["attendance-integrity-cases"].update({
    "title": "Attendance Integrity Cases",
    "singular": "Attendance Integrity Case",
    "columns": [
        ("employee", "Employee"), ("case_type", "Case Type"),
        ("severity", "Severity"), ("status", "Status"),
        ("reviewed_by", "Reviewed By"),
    ],
    "select_related": ["company", "employee", "attendance", "reviewed_by", "disciplinary_case"],
    "form_fields": ["resolution_reason"],
    "creatable": False,
    "deletable": False,
    "workflow_locked_statuses": {
        hr_models.AttendanceIntegrityCase.Status.CONFIRMED,
        hr_models.AttendanceIntegrityCase.Status.DISMISSED,
    },
    "workflow": {
        "ask-employee": {
            "label": "Ask Employee",
            "from": [hr_models.AttendanceIntegrityCase.Status.OPEN],
            "to": hr_models.AttendanceIntegrityCase.Status.ASKED,
            "handler": lambda instance, actor: transition_attendance_integrity_case(instance, "ask-employee", actor),
        },
        "confirm": {
            "label": "Confirm Violation",
            "from": [
                hr_models.AttendanceIntegrityCase.Status.OPEN,
                hr_models.AttendanceIntegrityCase.Status.ASKED,
            ],
            "to": hr_models.AttendanceIntegrityCase.Status.CONFIRMED,
            "primary": True,
            "handler": lambda instance, actor: transition_attendance_integrity_case(instance, "confirm", actor),
        },
        "dismiss": {
            "label": "Dismiss Case",
            "from": [
                hr_models.AttendanceIntegrityCase.Status.OPEN,
                hr_models.AttendanceIntegrityCase.Status.ASKED,
            ],
            "to": hr_models.AttendanceIntegrityCase.Status.DISMISSED,
            "handler": lambda instance, actor: transition_attendance_integrity_case(instance, "dismiss", actor),
        },
    },
})

HR_DETAIL_ENTITY_CONFIG["employee-lifecycle-tasks"].update({
    "title": "Employee Lifecycle Checklist Tasks",
    "singular": "Lifecycle Checklist Task",
    "columns": [
        ("name", "Task"), ("onboarding", "Onboarding"),
        ("offboarding", "Offboarding"), ("requires_evidence", "Evidence Required"),
        ("evidence_document", "Evidence Document"), ("status", "Status"),
    ],
    "select_related": ["onboarding__employee", "offboarding__employee", "evidence_document"],
    "form_fields": [],
    "creatable": False,
    "deletable": False,
    "workflow_locked_statuses": set(hr_models.EmployeeLifecycleTask.Status.values),
    "workflow": {
        "complete": {
            "label": "Complete Checklist Task",
            "from": [hr_models.EmployeeLifecycleTask.Status.PENDING],
            "to": hr_models.EmployeeLifecycleTask.Status.COMPLETED,
            "primary": True,
            "handler": lambda instance, actor, evidence_document_id=None: complete_lifecycle_task(
                instance, actor, evidence_document_id=evidence_document_id
            ),
            "request_fields": {"evidence_document_id": "evidence_document_id"},
        },
    },
})

HR_DETAIL_ENTITY_CONFIG["payroll-disbursements"].update({
    "creatable": False,
    "deletable": False,
    "workflow_locked_statuses": set(hr_models.PayrollDisbursement.Status.values),
    "workflow": {
        "confirm-payment": {
            "label": "Confirm Bank Payment",
            "from": [hr_models.PayrollDisbursement.Status.GENERATED],
            "to": hr_models.PayrollDisbursement.Status.COMPLETED,
            "primary": True,
        },
    },
    "columns": [
        ("reference", "Reference"), ("payroll_run", "Payroll Run"),
        ("amount", "Amount"), ("prepared_count", "Payslips"),
        ("payment_reference", "Bank Reference"), ("status", "Status"),
    ],
    "select_related": ["payroll_run"],
})

HR_DETAIL_ENTITY_CONFIG["employee-change-request-lines"].update(
    {
        "title": "Employee Change Request Details",
        "singular": "Employee Change Request Detail",
        "columns": [
            ("request", "Request"),
            ("field_name", "Field"),
            ("current_value", "Current Value"),
            ("requested_value", "Requested Value"),
        ],
        "form": EmployeeChangeRequestLineForm,
        "select_related": ["request", "request__employee"],
        "parent_request_filter": True,
    }
)
HR_DETAIL_ENTITY_CONFIG["attendance-change-request-lines"].update({
    "title": "Attendance Correction Lines",
    "singular": "Attendance Correction Line",
    "columns": [
        ("request", "Request"), ("attendance_date", "Date"),
        ("requested_check_in", "Check In"), ("requested_check_out", "Check Out"),
        ("snapshot_captured", "Snapshot Captured"),
    ],
    "form": AttendanceChangeRequestLineForm,
    "select_related": ["request", "request__employee"],
    "locks_with_parent_status": True,
})
HR_DETAIL_ENTITY_CONFIG["employee-change-request-history"].update(
    {
        "title": "Employee Change Request History",
        "singular": "Employee Change Request History",
        "columns": [
            ("request", "Request"),
            ("field_label", "Field"),
            ("value_before", "Before"),
            ("value_after", "After"),
            ("applied_at", "Applied At"),
        ],
        "select_related": ["request", "request__employee", "submitted_by"],
        "parent_request_filter": True,
    }
)

for relation_entity in (
    "employee-address-changes",
    "employee-emergency-contact-changes",
    "employee-bank-account-changes",
    "employee-dependent-changes",
    "employee-education-changes",
):
    HR_DETAIL_ENTITY_CONFIG[relation_entity]["parent_request_filter"] = True

HR_DETAIL_ENTITY_CONFIG["employee-change-relation-history"].update(
    {
        "title": "Employee Relationship Change History",
        "singular": "Employee Relationship Change History",
        "columns": [
            ("request", "Request"),
            ("relation_type", "Relationship"),
            ("submitted_by", "Submitted By"),
            ("applied_at", "Applied At"),
        ],
        "select_related": ["request", "request__employee", "submitted_by"],
        "parent_request_filter": True,
    }
)

HR_DETAIL_ENTITY_CONFIG["payroll-accounting-events"]["workflow"] = {
    "post": {"label": "Post Accounting", "from": ["pending", "failed"], "to": "posted", "primary": True, "service_controls_state": True},
}

HR_DETAIL_ENTITY_CONFIG["attendance-calculations"].update({
    "title": "Attendance Calculations",
    "singular": "Attendance Calculation",
    "columns": [
        ("attendance", "Attendance"),
        ("schedule", "Schedule"),
        ("worked_minutes", "Worked Minutes"),
        ("late_minutes", "Late Minutes"),
        ("overtime_minutes", "Overtime Minutes"),
        ("missing_check_out", "Missing Check-out"),
    ],
    "select_related": ["attendance__employee", "schedule", "shift"],
})

HR_DETAIL_ENTITY_CONFIG["attendance-status-definitions"].update({
    "title": "Attendance Statuses",
    "singular": "Attendance Status",
    "columns": [
        ("code", "Code"), ("name", "Status"), ("category", "Category"),
        ("sequence", "Sequence"), ("active", "Active"),
    ],
    "select_related": ["company"],
})

HR_DETAIL_ENTITY_CONFIG["attendance-formula-rules"].update({
    "title": "Attendance Formula Rules",
    "singular": "Attendance Formula Rule",
    "columns": [
        ("name", "Rule"), ("status_definition", "Status"),
        ("scope", "Scope"), ("priority", "Priority"), ("active", "Active"),
    ],
    "select_related": ["company", "status_definition", "employee", "department", "job_position"],
})

HR_DETAIL_ENTITY_CONFIG["attendance-status-lines"].update({
    "title": "Attendance Status Lines",
    "singular": "Attendance Status Line",
    "columns": [
        ("attendance", "Attendance"), ("status_definition", "Status"),
        ("is_primary", "Primary"), ("formula_rule", "Formula Rule"),
    ],
    "select_related": ["attendance__employee", "status_definition", "formula_rule"],
})

HR_DETAIL_ENTITY_CONFIG["attendance-integrity-cases"].update({
    "title": "Attendance Integrity Cases",
    "singular": "Attendance Integrity Case",
    "columns": [
        ("employee", "Employee"), ("case_type", "Case"),
        ("severity", "Severity"), ("status", "Status"),
        ("reviewed_by", "Reviewed By"), ("reviewed_at", "Reviewed At"),
    ],
    "select_related": ["company", "employee", "attendance", "reviewed_by", "disciplinary_case"],
})
