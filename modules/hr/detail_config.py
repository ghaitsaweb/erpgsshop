"""CRUD registry for detailed HR PRD records not covered by the base screens."""

from django.db import models
from django.utils import timezone

from core.models import Attendance

from . import models as hr_models
from .attendance_views import (
    EmployeeAttendanceForm,
    attendance_change_detail_context,
    attendance_change_line_attachment,
    attendance_detail_context,
    attendance_list_context,
    create_attendance_change_request,
    edit_attendance_change_request,
    filter_attendance_list,
    prepare_attendance_change_request_form,
)
from .attendance_recompute import (
    AttendanceRecomputeForm,
    apply_all_recompute,
    apply_recompute_transaction,
    attendance_recompute_detail_context,
    create_attendance_recompute,
    exclude_recompute_transaction,
    include_recompute_transaction,
    reject_all_recompute,
    reject_recompute_transaction,
)
from .attendance_changes import (
    approve_attendance_change_request,
    cancel_attendance_change_request,
    reject_attendance_change_request,
    submit_attendance_change_request,
)
from .attendance_integrity import transition_attendance_integrity_case
from .raw_attendance import (
    edit_raw_attendance,
    filter_raw_attendance_list,
    raw_attendance_deletable,
    raw_attendance_list_columns,
    raw_attendance_list_context,
    reset_raw_attendance_to_pending,
    transition_raw_attendance,
)
from .overtime_rule_forms import OvertimeRuleForm
from .overtime_rule_views import (
    filter_overtime_rule_list,
    overtime_rule_create,
    overtime_rule_workspace,
)
from .overtime_forms import OvertimeRequestForm
from .overtime_views import (
    filter_overtime_list,
    overtime_create,
    overtime_list_metrics,
    overtime_workspace,
)
from .payroll_periods import transition_payroll_period_line
from .contract_views import (
    contract_attachment_download,
    contract_create,
    contract_list_metrics,
    contract_workspace,
    create_contract_allowance_from_form,
    filter_contract_list,
)
from .document_bulk_upload import (
    apply_employee_document_bulk_upload,
    process_employee_document_bulk_upload,
)
from .document_dashboard import employee_document_create_initial, employee_document_dashboard
from .document_lifecycle import transition_employee_document
from .document_notifications import send_manual_document_expiry_reminder
from .disciplinary_views import disciplinary_create, disciplinary_workspace
from .contracts import transition_employment_contract
from .lifecycle_checklists import (
    confirm_lifecycle_task,
    review_lifecycle_task,
    transition_lifecycle_process,
    update_lifecycle_task_deadline,
)
from .forms import (
    AttendanceChangeRequestForm,
    AttendanceChangeRequestLineForm,
    ContractAllowanceForm,
    DisciplinaryStageForm,
    EmployeeChangeRequestLineForm,
    EmployeeChecklistForm,
    EmployeeDocumentBulkUploadForm,
    EmployeeDocumentForm,
    EmployeeDisciplinaryForm,
    LeaveEncashmentForm,
    LeaveAllocationRequestForm,
    LeaveAllocationForm,
    LeaveRequestForm,
    EmployeeOffboardingForm,
    EmployeeOnboardingForm,
    EmploymentContractForm,
    OffboardingChecklistForm,
    OnboardingChecklistForm,
    RawAttendanceForm,
)
from .leave_buckets import current_allocation_availability
from .leave_encashments import transition_leave_encashment
from .leave_opening_balances import finalize_leave_opening_balance
from .leave_requests import transition_leave_request
from .leave_allocation_requests import transition_leave_allocation_request
from .payroll_workflow import transition_payroll_disbursement
from .recruitment import (
    transition_candidate_blacklist,
    handoff_recruitment_application_workflow,
    transition_recruitment_application,
    transition_recruitment_interview,
    reschedule_recruitment_interview_workflow,
    transition_recruitment_offer,
    transition_recruitment_offer_letter,
    fulfill_manpower_requisition_workflow,
    transition_interview_evaluation,
    transition_interview_panel,
    transition_scorecard_template,
)
from .recruitment_pipeline import transition_recruitment_application_stage, transition_recruitment_assessment
from .employee_finance import (
    post_cash_advance_disbursement,
    post_cash_advance_return,
    post_expense_reimbursement,
    transition_employee_loan_request,
    transition_travel_request,
)


ENTITY_MODELS = {
    "overtime": hr_models.OvertimeRequest,
    "attendance": Attendance,
    "raw-attendance": hr_models.RawAttendance,
    "attendance-change-requests": hr_models.AttendanceChangeRequest,
    "attendance-recomputes": hr_models.AttendanceRecompute,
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
    "onboarding-checklists": hr_models.EmployeeChecklistTemplate,
    "offboarding-checklists": hr_models.EmployeeChecklistTemplate,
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
    "hr-settings": hr_models.HRSetting,
    "attendance-recompute-transactions": hr_models.AttendanceRecomputeTransaction,
    "attendance-change-request-lines": hr_models.AttendanceChangeRequestLine,
    "attendance-calculations": hr_models.AttendanceCalculation,
    "attendance-status-definitions": hr_models.AttendanceStatusDefinition,
    "attendance-formula-rules": hr_models.AttendanceFormulaRule,
    "attendance-status-lines": hr_models.AttendanceStatusLine,
    "attendance-integrity-cases": hr_models.AttendanceIntegrityCase,
    "leave-bulk-operations": hr_models.LeaveBulkOperation,
    "leave-requests": hr_models.LeaveRequest,
    "leave-types": hr_models.LeaveType,
    "leave-blackout-periods": hr_models.LeaveBlackoutPeriod,
    "leave-allocations": hr_models.LeaveAllocation,
    "leave-allocation-requests": hr_models.LeaveAllocationRequest,
    "leave-structures": hr_models.LeaveStructure,
    "leave-structure-lines": hr_models.LeaveStructureLine,
    "leave-opening-balances": hr_models.LeaveOpeningBalance,
    "leave-movements": hr_models.LeaveMovement,
    "leave-buckets": hr_models.LeaveBucket,
    "leave-bucket-consumptions": hr_models.LeaveBucketConsumption,
    "leave-encashments": hr_models.LeaveEncashment,
    "leave-encashment-buckets": hr_models.LeaveEncashmentBucket,
    "employee-leave-structure-assignments": hr_models.EmployeeLeaveStructureAssignment,
    "payroll-disbursements": hr_models.PayrollDisbursement,
    "payroll-disbursement-lines": hr_models.PayrollDisbursementLine,
    "payroll-accounting-events": hr_models.PayrollAccountingEvent,
    "payroll-period-lines": hr_models.PayrollPeriodLine,
    "payroll-work-data-cutoffs": hr_models.PayrollWorkDataCutoff,
    "salary-payslip-types": hr_models.SalaryPayslipType,
    "salary-package-lines": hr_models.SalaryPackageLine,
    "payslip-lines": hr_models.PayslipLine,
    "payslip-variable-lines": hr_models.PayslipVariableLine,
    "payroll-preview-components": hr_models.PayrollRunPreviewComponent,
    "payroll-preview-variables": hr_models.PayrollRunPreviewVariable,
    "employee-loan-offers": hr_models.EmployeeLoanOffer,
    "career-transition-change-history": hr_models.CareerTransitionChangeHistory,
    "overtime-rules": hr_models.OvertimeRule,
    "work-patterns": hr_models.WorkPattern,
    "training-categories": hr_models.TrainingCategory,
    "face-recognition-profiles": hr_models.FaceRecognitionProfile,
    "expense-product-categories": hr_models.ExpenseProductCategory,
    "hr-workflow-audits": hr_models.HRWorkflowAudit,
    "candidate-merge-audits": hr_models.CandidateMergeAudit,
    "recruitment-offer-letter-templates": hr_models.RecruitmentOfferLetterTemplate,
    "recruitment-offer-letters": hr_models.RecruitmentOfferLetter,
    "recruitment-offer-letter-audits": hr_models.RecruitmentOfferLetterAudit,
    "recruitment-interviewer-availability": hr_models.RecruitmentInterviewerAvailability,
    "manpower-requisitions": hr_models.ManpowerRequisition,
    "manpower-plan-periods": hr_models.ManpowerPlanPeriod,
    "manpower-plans": hr_models.ManpowerPlan,
    "manpower-plan-lines": hr_models.ManpowerPlanLine,
    "manpower-requisition-fulfillments": hr_models.ManpowerRequisitionFulfillment,
    "recruitment-interview-history": hr_models.RecruitmentInterviewHistory,
    "recruitment-interview-notifications": hr_models.RecruitmentInterviewNotification,
    "recruitment-pipelines": hr_models.RecruitmentPipeline,
    "recruitment-stages": hr_models.RecruitmentStage,
    "recruitment-stage-assessments": hr_models.RecruitmentStageAssessment,
    "recruitment-stage-history": hr_models.RecruitmentStageHistory,
    "recruitment-application-assessments": hr_models.RecruitmentApplicationAssessment,
    "cash-advance-disbursements": hr_models.CashAdvanceDisbursement,
    "cash-advance-returns": hr_models.CashAdvanceReturn,
    "travel-request-lines": hr_models.TravelRequestLine,
    "expense-claim-attachments": hr_models.HRExpenseClaimAttachment,
    "expense-claim-tax-lines": hr_models.HRExpenseClaimTaxLine,
    "expense-reimbursements": hr_models.HRExpenseReimbursement,
    "employee-loan-request-history": hr_models.EmployeeLoanRequestHistory,
    "employee-loan-schedule-snapshots": hr_models.EmployeeLoanScheduleSnapshot,
    "hr-country-policies": hr_models.HRCountryPolicyProfile,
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
        "payslip-lines",
        "payslip-variable-lines",
        "payroll-preview-components",
        "payroll-preview-variables",
        "attendance-calculations",
        "attendance-status-lines",
        "cash-advance-disbursements",
        "cash-advance-returns",
        "expense-claim-attachments",
        "expense-claim-tax-lines",
        "expense-reimbursements",
        "employee-loan-request-history",
        "employee-loan-schedule-snapshots",
    }:
        config.update({"creatable": False, "editable": False, "deletable": False})
    return config


def _lifecycle_detail_context(request, instance):
    preview_rows = list(
        instance.checklist_tasks.select_related("responsible_user", "template")
        .defer("attachment_content")
        .order_by("sequence", "pk")[:51]
    )
    counts = instance.checklist_tasks.order_by().aggregate(
        total=models.Count("pk"),
        completed=models.Count(
            "pk", filter=models.Q(status=hr_models.EmployeeLifecycleTask.Status.COMPLETED)
        ),
        need_confirmation=models.Count(
            "pk",
            filter=models.Q(
                status=hr_models.EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION
            ),
        ),
        overdue=models.Count(
            "pk",
            filter=(
                models.Q(deadline__lt=timezone.localdate())
                & ~models.Q(status=hr_models.EmployeeLifecycleTask.Status.COMPLETED)
            ),
        ),
    )
    activities = list(
        instance.activity_logs.select_related("actor").order_by("-created_at", "-pk")[:20]
    )
    if isinstance(instance, hr_models.EmployeeOnboarding):
        score_rows = [
            ("Asset Checklist", instance.asset_checklist_weight, 0),
            ("Checklist", instance.checklist_weight, instance.weighted_score),
            ("E-Learning", instance.elearning_weight, 0),
            ("Training", instance.training_weight, 0),
        ]
    else:
        score_rows = [
            ("Offboarding Checklist", instance.checklist_weight, instance.weighted_score),
            ("Asset Checklist", instance.asset_checklist_weight, 0),
            ("Exit Interview", instance.exit_interview_weight, 0),
        ]
    lifecycle_tab = request.GET.get("tab", "overview")
    if lifecycle_tab not in {
        "overview", "main", "checklist", "asset", "training", "elearning", "scoring", "notes",
    }:
        lifecycle_tab = "overview"
    return {
        "lifecycle_tasks_preview": preview_rows[:50],
        "lifecycle_tasks_has_more": len(preview_rows) > 50,
        "lifecycle_counts": counts,
        "lifecycle_activities": activities,
        "lifecycle_score_rows": score_rows,
        "lifecycle_tab": lifecycle_tab,
    }


def _onboarding_checklist_list(_request, queryset):
    return queryset.filter(lifecycle=hr_models.EmployeeChecklist.Lifecycle.ONBOARDING)


def _offboarding_checklist_list(_request, queryset):
    return queryset.filter(lifecycle=hr_models.EmployeeChecklist.Lifecycle.OFFBOARDING)


HR_DETAIL_ENTITY_CONFIG = {entity: _build_config(entity, model) for entity, model in ENTITY_MODELS.items()}


def _leave_request_handler(instance, action, actor, request):
    return transition_leave_request(instance, action, actor, reason=request.POST.get("reason", ""))


def _leave_encashment_handler(instance, action, actor, _request):
    return transition_leave_encashment(instance, action, actor)


def _leave_opening_balance_handler(instance, _action, actor, _request):
    return finalize_leave_opening_balance(instance, actor)


def _leave_allocation_request_handler(instance, action, actor, request):
    return transition_leave_allocation_request(
        instance, action, actor, decision_note=request.POST.get("decision_note", "")
    )


def _create_leave_allocation_request(form, actor):
    instance = form.save(commit=False)
    instance.requested_by = actor
    if instance.employee_id and not instance.company_id:
        instance.company_id = instance.employee.company_id
    instance.full_clean()
    instance.save()
    form.save_m2m()


def _leave_allocation_list_enricher(page_items, _request):
    availability = current_allocation_availability(page_items)
    for allocation in page_items:
        allocation.available_days = availability[allocation.pk]


def _leave_request_delete_blocker(instance):
    if instance.status != hr_models.LeaveRequest.Status.DRAFT:
        return "Only draft leave requests can be deleted; use the workflow for later states."
    return ""


def _leave_opening_balance_delete_blocker(instance):
    if instance.status != hr_models.LeaveOpeningBalance.Status.DRAFT:
        return "Finalized opening balances cannot be deleted."
    return ""

HR_DETAIL_ENTITY_CONFIG["leave-requests"].update({
    "title": "Leave Requests",
    "singular": "Leave Request",
    "columns": [
        ("employee", "Employee"), ("leave_type", "Type"), ("start_date", "Start"),
        ("end_date", "End"), ("portion", "Portion"), ("urgent_leave", "Urgent"),
        ("hour_from", "From Hour"), ("hour_to", "To Hour"), ("days", "Days"),
        ("attachment_name", "Evidence"), ("status", "Status"),
    ],
    "search": ["employee__employee_id", "employee__name", "leave_type"],
    "form": LeaveRequestForm,
    "select_related": ["employee", "leave_type_record", "approver"],
    "defer": ["attachment_content"],
    "workflow": {
        **{
            key: {**APPROVAL_WORKFLOW[key], "approval_action": key}
            for key in ("submit", "approve", "reject")
        },
        "request_revision": {
            "label": "Request Revision",
            "from": ["submitted"],
            "to": "draft",
            "optional_reason_label": "Revision note",
            "handler": _leave_request_handler,
        },
        "cancel": {"label": "Cancel", "from": ["draft", "submitted", "approved"], "to": "cancelled", "handler": _leave_request_handler},
    },
    "workflow_handler_receives_action": True,
    "workflow_locked_statuses": {"submitted", "approved", "rejected", "cancelled"},
    "delete_blocker": _leave_request_delete_blocker,
})

HR_DETAIL_ENTITY_CONFIG["hr-settings"].update({
    "title": "HR Settings",
    "singular": "HR Settings",
    "columns": [("company", "Company"), ("standard_hours_per_day", "Hours/Day"), ("attendance_tolerance_minutes", "Tolerance Minutes"), ("leave_approval_levels", "Leave Levels"), ("payroll_currency", "Currency")],
    "search": ["company__name", "payroll_currency"],
    "form_fields": [
        "company", "standard_hours_per_day", "attendance_tolerance_minutes",
        "leave_approval_levels", "overtime_approval_required",
        "overtime_applied_to", "overtime_extra_leave_type",
        "combine_split_overtime_periods", "actual_overtime_from_attendance",
        "actual_overtime_allow_exceed_planned", "employee_change_request_attachment",
        "attendance_change_past_date_limit", "attendance_change_attachment",
        "use_face_recognition", "face_similarity_threshold",
        "allow_out_of_radius_attendance", "payroll_currency",
    ],
    "select_related": ["company", "overtime_extra_leave_type"],
})
HR_DETAIL_ENTITY_CONFIG["leave-types"].update({
    "title": "Leave Types",
    "singular": "Leave Type",
    "columns": [
        ("code", "Code"), ("name", "Leave Type"), ("annual_entitlement", "Annual Entitlement"),
        ("allow_hourly_leave", "Hourly"), ("allow_urgent_leave", "Urgent"), ("paid", "Paid"),
        ("active", "Active"),
    ],
    "search": ["code", "name"],
    "form_fields": [
        "company", "code", "name", "annual_entitlement", "day_count_by", "allow_hourly_leave",
        "allow_urgent_leave", "allow_additional_request_from_employee", "eligible_gender", "min_tenure_value", "min_tenure_unit",
        "max_days_per_request", "max_consecutive_days", "cooling_period_days", "notice_flat_days",
        "allow_past_date", "max_past_days", "allow_leave_encashment", "max_encashment_days",
        "min_retained_balance", "allow_partial_encashment", "encashment_calculation_method",
        "flat_cash_amount", "paid", "requires_attachment", "attachment_trigger",
        "attachment_exceed_n_days", "max_file_size_mb", "active",
    ],
    "select_related": ["company"],
})

HR_DETAIL_ENTITY_CONFIG["leave-blackout-periods"].update({
    "title": "Leave Blackout Periods",
    "singular": "Leave Blackout Period",
    "columns": [
        ("leave_type", "Leave Type"), ("date_start", "Start"), ("date_end", "End"),
        ("reason", "Reason"), ("active", "Active"),
    ],
    "search": ["leave_type__name", "leave_type__code", "reason"],
    "form_fields": ["leave_type", "date_start", "date_end", "reason", "active"],
    "select_related": ["leave_type", "leave_type__company"],
})

HR_DETAIL_ENTITY_CONFIG["leave-allocations"].update({
    "title": "Leave Allocations",
    "singular": "Leave Allocation",
    "columns": [
        ("employee", "Employee"), ("leave_type", "Leave Type"), ("year", "Year"),
        ("allocated_days", "Allocated"), ("used_days", "Used"), ("balance_days", "Unconsumed"),
        ("available_days", "Available Today"), ("expires_on", "Expires"), ("status", "Status"),
    ],
    "search": ["employee__employee_id", "employee__name", "leave_type__name"],
    "form": LeaveAllocationForm,
    "select_related": ["employee", "leave_type"],
    "workflow": APPROVAL_WORKFLOW,
    "workflow_locked_statuses": {"submitted", "approved", "rejected", "cancelled"},
    "deletable": False,
    "list_item_enricher": _leave_allocation_list_enricher,
})

HR_DETAIL_ENTITY_CONFIG["leave-allocation-requests"].update({
    "title": "Leave Allocation Requests",
    "singular": "Leave Allocation Request",
    "columns": [
        ("reference", "Reference"), ("employee", "Employee"), ("request_type", "Allocation Type"),
        ("leave_type", "Leave Type"), ("start_date", "Start Date"), ("end_date", "End Date"),
        ("days", "Days"), ("status", "Status"),
    ],
    "search": ["reference", "employee__employee_id", "employee__name", "leave_type__name", "reason"],
    "form": LeaveAllocationRequestForm,
    "select_related": ["employee", "leave_type", "requested_by", "approver"],
    "self_scope_lookup": "employee__user",
    "workflow": {
        "submit": {"label": "Submit", "from": ["draft"], "to": "submitted", "primary": True, "approval_action": "submit"},
        "approve": {"label": "Approve", "from": ["submitted"], "to": "approved", "primary": True, "approval_action": "approve"},
        "reject": {"label": "Refuse", "from": ["submitted"], "to": "rejected", "approval_action": "reject"},
        "cancel": {"label": "Cancel", "from": ["draft", "submitted"], "to": "cancelled", "handler": _leave_allocation_request_handler},
    },
    "workflow_handler_receives_action": True,
    "workflow_locked_statuses": {"submitted", "approved", "rejected", "cancelled"},
    "create_form_handler": _create_leave_allocation_request,
    "create_success_message": "Leave Allocation Request created successfully.",
    "deletable": False,
})

HR_DETAIL_ENTITY_CONFIG.update({
    "candidate-merge-audits": {
        "model": hr_models.CandidateMergeAudit,
        "title": "Candidate Merge History",
        "singular": "Candidate Merge Audit",
        "columns": [
            ("primary_candidate", "Primary Candidate"),
            ("secondary_candidate", "Merged Candidate"),
            ("merged_by", "Merged By"),
            ("merged_at", "Merged At"),
            ("moved_application_count", "Applications Moved"),
            ("moved_blacklist_count", "Blacklist Entries Moved"),
        ],
        "search": ["primary_candidate__name", "secondary_candidate__name", "reason"],
        "form_fields": [],
        "select_related": ["company", "primary_candidate", "secondary_candidate", "merged_by"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "recruitment-offer-letter-templates": {
        "model": hr_models.RecruitmentOfferLetterTemplate,
        "title": "Offering Letter Templates",
        "singular": "Offering Letter Template",
        "columns": [("code", "Code"), ("name", "Template"), ("company", "Company"), ("active", "Active")],
        "search": ["code", "name"],
        "form_fields": ["company", "code", "name", "description", "document_content", "email_subject", "email_body", "active"],
        "select_related": ["company"],
    },
    "recruitment-offer-letters": {
        "model": hr_models.RecruitmentOfferLetter,
        "title": "Offering Letters",
        "singular": "Offering Letter",
        "columns": [
            ("number", "Number"), ("application", "Application"), ("template", "Template"),
            ("offered_salary", "Salary"), ("offer_expiration_date", "Expires"), ("status", "Status"),
        ],
        "search": ["application__candidate__name", "application__candidate__email", "template__name"],
        "form_fields": [
            "company", "application", "template", "offered_salary", "currency", "pay_frequency",
            "proposed_joining_date", "contract_type", "benefits", "other_compensation",
            "offer_expiration_date", "document_content", "email_subject", "email_body",
        ],
        "select_related": ["company", "application__candidate", "application__job_position", "application__recruiter", "template"],
        "workflow": {
            "submit": {"label": "Submit for Approval", "from": ["draft"], "to": "waiting_approval", "primary": True, "handler": transition_recruitment_offer_letter},
            "approve": {"label": "Approve", "from": ["waiting_approval"], "to": "approved", "primary": True, "handler": transition_recruitment_offer_letter},
            "reject": {"label": "Reject", "from": ["waiting_approval"], "to": "rejected", "reason_label": "Rejection reason", "handler": transition_recruitment_offer_letter},
            "return-to-draft": {"label": "Return to Draft", "from": ["rejected"], "to": "draft", "handler": transition_recruitment_offer_letter},
            "finalize": {"label": "Finalize", "from": ["approved"], "to": "finalized", "primary": True, "handler": transition_recruitment_offer_letter},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"waiting_approval", "approved", "rejected", "finalized", "sent", "cancelled"},
        "deletable": False,
    },
    "recruitment-offer-letter-audits": {
        "model": hr_models.RecruitmentOfferLetterAudit,
        "title": "Offering Letter Audit History",
        "singular": "Offering Letter Audit",
        "columns": [("letter", "Letter"), ("event", "Event"), ("status_before", "Before"), ("status_after", "After"), ("actor", "Actor"), ("created_at", "When")],
        "search": ["letter__application__candidate__name", "event", "reason"],
        "form_fields": [],
        "select_related": ["company", "letter", "letter__application__candidate", "actor"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "recruitment-interviewer-availability": {
        "model": hr_models.RecruitmentInterviewerAvailability,
        "title": "Interviewer Availability",
        "singular": "Interviewer Availability",
        "columns": [("interviewer", "Interviewer"), ("weekday", "Weekday"), ("start_time", "Start"), ("end_time", "End"), ("timezone_name", "Timezone"), ("status", "Status")],
        "search": ["interviewer__username", "interviewer__first_name", "interviewer__last_name", "timezone_name"],
        "form_fields": ["company", "interviewer", "availability_type", "weekday", "availability_date", "start_time", "end_time", "timezone_name", "status"],
        "select_related": ["company", "interviewer"],
    },
    "recruitment-applications": {
        "model": hr_models.RecruitmentApplication,
        "title": "Recruitment Applications",
        "singular": "Recruitment Application",
        "columns": [("reference", "Reference"), ("candidate", "Candidate"), ("job_position", "Job Position"), ("pipeline", "Pipeline"), ("current_stage", "Current Stage"), ("stage_entered_at", "Stage Entered"), ("stage_sla_deadline", "SLA Deadline"), ("applied_date", "Applied"), ("recruiter", "Recruiter"), ("status", "Legacy Stage"), ("outcome", "Outcome"), ("employee", "Employee"), ("employee_handoff_at", "Employee Handoff At"), ("disposition_reason", "Disposition Reason"), ("disposition_at", "Disposition At"), ("disposition_by", "Disposition By")],
        "search": ["candidate__name", "candidate__email", "job_position__name"],
        "form_fields": ["company", "candidate", "job_position", "pipeline", "current_stage", "applied_date", "source", "recruiter", "score", "screening_notes", "assessment_type", "expected_salary", "proposed_salary", "offer_date", "offer_accepted", "start_date"],
        "select_related": ["company", "candidate", "job_position", "pipeline", "current_stage", "recruiter", "disposition_by", "employee", "employee_handoff_by"],
        "view_modes": ("kanban", "list", "form"),
        "kanban_group_by": "status",
        "workflow": {
            "screen": {"label": "Start Screening", "from": ["applied"], "to": "screening", "primary": True, "handler": transition_recruitment_application},
            "schedule-interview": {"label": "Move to Interview", "from": ["screening"], "to": "interview", "primary": True, "handler": transition_recruitment_application},
            "make-offer": {"label": "Move to Offer", "from": ["interview"], "to": "offer", "primary": True, "handler": transition_recruitment_application},
            "hire": {"label": "Hire", "from": ["offer"], "to": "hired", "primary": True, "handler": transition_recruitment_application},
            "handoff-to-employee": {"label": "Handoff to Employee", "from": ["hired"], "to": "hired", "handler": handoff_recruitment_application_workflow, "employee_label": "Employee ID or Employee Record ID", "note_label": "Handoff note", "preserve_status": True},
            "reject": {"label": "Reject", "from": ["applied", "screening", "interview", "offer"], "to": "rejected", "reason_label": "Rejection reason", "handler": transition_recruitment_application},
            "withdraw": {"label": "Withdraw", "from": ["applied", "screening", "interview", "offer"], "to": "withdrawn", "reason_label": "Withdrawal reason", "handler": transition_recruitment_application},
            "move-next": {"label": "Move to Next Configured Stage", "from": ["applied", "screening", "interview", "offer"], "to": "same", "handler": transition_recruitment_application_stage, "preserve_status": True},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"hired", "rejected", "withdrawn"},
        "deletable": False,
    },
    "manpower-requisitions": {
        "model": hr_models.ManpowerRequisition,
        "title": "Manpower Requisitions",
        "singular": "Manpower Requisition",
        "columns": [
            ("reference", "Reference"), ("request_type", "Type"), ("job_position", "Job Position"),
            ("requested_headcount", "Headcount"), ("expected_join_date", "Expected Join"),
            ("status", "Status"), ("fulfilled_headcount", "Fulfilled"), ("requested_by", "Requested By"), ("approver", "Approver"),
        ],
        "search": ["job_position__name", "department__name", "reason"],
        "form_fields": [
            "company", "request_type", "plan", "plan_line", "department", "job_position",
            "requested_headcount", "expected_join_date", "reason", "source_application",
        ],
        "select_related": [
            "company", "plan", "plan_line", "department", "job_position", "requested_by", "approver",
            "source_application",
        ],
        "workflow": {
            "submit": {"label": "Submit for Approval", "from": ["draft"], "to": "submitted", "primary": True, "approval_action": "submit"},
            "approve": {"label": "Approve", "from": ["submitted"], "to": "approved", "primary": True, "approval_action": "approve"},
            "reject": {"label": "Reject", "from": ["submitted"], "to": "rejected", "reason_label": "Rejection reason", "approval_action": "reject"},
            "cancel": {"label": "Cancel", "from": ["draft", "submitted"], "to": "cancelled"},
            "fulfill": {"label": "Record Fulfillment", "from": ["approved"], "to": "approved", "handler": fulfill_manpower_requisition_workflow, "employee_label": "Employee ID or Employee Record ID", "note_label": "Fulfillment note", "preserve_status": True},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"submitted", "approved", "rejected", "cancelled"},
        "deletable": False,
    },
    "manpower-requisition-fulfillments": {
        "model": hr_models.ManpowerRequisitionFulfillment,
        "title": "Manpower Requisition Fulfillments",
        "singular": "Manpower Requisition Fulfillment",
        "columns": [("requisition", "Requisition"), ("employee", "Employee"), ("fulfilled_at", "Fulfilled At"), ("fulfilled_by", "Recorded By"), ("note", "Note")],
        "search": ["requisition__job_position__name", "employee__name", "employee__employee_id", "note"],
        "form_fields": ["requisition", "employee", "note"],
        "select_related": ["company", "requisition", "employee", "fulfilled_by"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "manpower-plan-periods": {
        "model": hr_models.ManpowerPlanPeriod,
        "title": "Manpower Plan Periods",
        "singular": "Manpower Plan Period",
        "columns": [("name", "Period"), ("planning_year", "HR Year"), ("start_date", "Start"), ("end_date", "End"), ("active", "Active")],
        "search": ["name", "planning_year__name"],
        "form_fields": ["company", "planning_year", "name", "start_date", "end_date", "active"],
        "select_related": ["company", "planning_year"],
    },
    "manpower-plans": {
        "model": hr_models.ManpowerPlan,
        "title": "Manpower Plans",
        "singular": "Manpower Plan",
        "columns": [("name", "Plan"), ("planning_year", "HR Year"), ("planning_period", "Period"), ("status", "Status"), ("requested_by", "Requested By"), ("approver", "Approver")],
        "search": ["name", "planning_year__name", "planning_period__name", "notes"],
        "form_fields": ["company", "name", "planning_year", "planning_period", "notes"],
        "select_related": ["company", "planning_year", "planning_period", "requested_by", "approver"],
        "workflow": {
            "submit": {"label": "Submit for Approval", "from": ["draft"], "to": "submitted", "primary": True, "approval_action": "submit"},
            "approve": {"label": "Approve", "from": ["submitted"], "to": "approved", "primary": True, "approval_action": "approve"},
            "reject": {"label": "Reject", "from": ["submitted"], "to": "rejected", "reason_label": "Rejection reason", "approval_action": "reject"},
            "cancel": {"label": "Cancel", "from": ["draft", "submitted"], "to": "cancelled"},
        },
        "workflow_locked_statuses": {"submitted", "approved", "rejected", "cancelled"},
        "deletable": False,
    },
    "manpower-plan-lines": {
        "model": hr_models.ManpowerPlanLine,
        "title": "Manpower Plan Lines",
        "singular": "Manpower Plan Line",
        "columns": [("plan", "Plan"), ("department", "Department"), ("job_position", "Job Position"), ("planned_add", "Planned Add"), ("planned_replace", "Planned Replace")],
        "search": ["plan__name", "department__name", "job_position__name"],
        "form_fields": ["company", "plan", "department", "job_position", "planned_add", "planned_replace"],
        "select_related": ["company", "plan", "department", "job_position"],
        "deletable": False,
    },
    "candidate-blacklist-entries": {
        "model": hr_models.CandidateBlacklistEntry,
        "title": "Candidate Blacklist Entries",
        "singular": "Candidate Blacklist Entry",
        "columns": [("candidate", "Candidate"), ("company", "Company"), ("status", "Status"), ("blacklisted_until", "Until"), ("reason", "Reason")],
        "search": ["candidate__name", "candidate__email", "reason"],
        "form_fields": ["company", "candidate", "reason", "blacklisted_until"],
        "select_related": ["company", "candidate", "created_by", "removed_by"],
        "workflow": {
            "blacklist": {"label": "Blacklist Candidate", "from": ["draft"], "to": "active", "primary": True, "handler": transition_candidate_blacklist},
            "remove": {"label": "Remove from Blacklist", "from": ["active"], "to": "removed", "reason_label": "Removal reason", "handler": transition_candidate_blacklist},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"removed"},
        "deletable": False,
    },
    "recruitment-interviews": {
        "model": hr_models.RecruitmentInterview,
        "title": "Recruitment Interviews",
        "singular": "Recruitment Interview",
        "columns": [("application", "Application"), ("interview_type", "Type"), ("interviewer", "Interviewer"), ("scheduled_start", "Start"), ("scheduled_end", "End"), ("schedule_version", "Version"), ("status", "Status")],
        "search": ["application__candidate__name", "application__job_position__name", "interviewer__username", "feedback"],
        "form_fields": ["company", "application", "interviewer", "interview_type", "meeting_method", "scheduled_start", "scheduled_end", "score", "feedback"],
        "select_related": ["company", "application__candidate", "application__job_position", "interviewer"],
        "workflow": {
            "complete": {"label": "Complete", "from": ["scheduled"], "to": "completed", "primary": True, "handler": transition_recruitment_interview},
            "cancel": {"label": "Cancel", "from": ["scheduled"], "to": "cancelled", "reason_label": "Cancellation reason", "handler": transition_recruitment_interview},
            "reschedule": {"label": "Reschedule", "from": ["scheduled"], "to": "scheduled", "handler": reschedule_recruitment_interview_workflow, "reschedule_fields": True, "preserve_status": True},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"completed", "cancelled"},
        "deletable": False,
    },
    "recruitment-interview-history": {
        "model": hr_models.RecruitmentInterviewHistory,
        "title": "Recruitment Interview History",
        "singular": "Recruitment Interview History",
        "columns": [("interview", "Interview"), ("event_type", "Event"), ("old_start", "Old Start"), ("new_start", "New Start"), ("reason", "Reason"), ("changed_by", "Changed By"), ("changed_at", "Changed At")],
        "search": ["interview__application__candidate__name", "reason"],
        "form_fields": [],
        "select_related": ["company", "interview", "interview__application__candidate", "changed_by"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "recruitment-interview-notifications": {
        "model": hr_models.RecruitmentInterviewNotification,
        "title": "Recruitment Interview Notifications",
        "singular": "Recruitment Interview Notification",
        "columns": [("interview", "Interview"), ("event_type", "Event"), ("recipient_type", "Recipient Type"), ("recipient_email", "Recipient"), ("scheduled_for", "Scheduled For"), ("status", "Status"), ("attempt_count", "Attempts"), ("last_error", "Last Error")],
        "search": ["interview__application__candidate__name", "recipient_email", "subject", "last_error"],
        "form_fields": [],
        "select_related": ["company", "interview", "interview__application__candidate"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "recruitment-offers": {
        "model": hr_models.RecruitmentOffer,
        "title": "Recruitment Offers",
        "singular": "Recruitment Offer",
        "columns": [("offer_number", "Offer"), ("application", "Application"), ("offered_salary", "Salary"), ("currency", "Currency"), ("offer_date", "Date"), ("status", "Status")],
        "search": ["application__candidate__name", "application__job_position__name", "currency", "terms"],
        "form_fields": ["company", "application", "offered_salary", "currency", "pay_frequency", "offer_date", "expires_on", "proposed_start_date", "terms"],
        "select_related": ["company", "application__candidate", "application__job_position"],
        "workflow": {
            "send": {"label": "Send Offer", "from": ["draft"], "to": "sent", "primary": True, "handler": transition_recruitment_offer},
            "accept": {"label": "Accept Offer", "from": ["sent"], "to": "accepted", "primary": True, "handler": transition_recruitment_offer},
            "reject": {"label": "Reject Offer", "from": ["sent"], "to": "rejected", "reason_label": "Rejection reason", "handler": transition_recruitment_offer},
            "cancel": {"label": "Cancel Offer", "from": ["draft", "sent"], "to": "cancelled", "handler": transition_recruitment_offer},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"accepted", "rejected", "cancelled"},
        "deletable": False,
    },
    "recruitment-scorecard-templates": {
        "model": hr_models.RecruitmentScorecardTemplate,
        "title": "Recruitment Scorecard Templates",
        "singular": "Scorecard Template",
        "columns": [("code", "Code"), ("name", "Template"), ("version", "Version"), ("status", "Status")],
        "search": ["code", "name"],
        "form_fields": ["company", "code", "name", "description", "version"],
        "select_related": ["company", "superseded_by"],
        "workflow": {
            "publish": {"label": "Publish", "from": ["draft"], "to": "active", "primary": True, "handler": transition_scorecard_template},
            "archive": {"label": "Archive", "from": ["active"], "to": "archived", "handler": transition_scorecard_template},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"active", "archived"},
        "deletable": False,
    },
    "recruitment-scorecard-criteria": {
        "model": hr_models.RecruitmentScorecardCriterion,
        "title": "Recruitment Scorecard Criteria",
        "singular": "Scorecard Criterion",
        "columns": [("template", "Template"), ("sequence", "Sequence"), ("label", "Criterion"), ("weight", "Weight"), ("is_required", "Required")],
        "search": ["label", "template__name"],
        "form_fields": ["company", "template", "sequence", "label", "weight", "minimum_score", "is_required", "rubric"],
        "select_related": ["company", "template"],
        "deletable": False,
    },
    "recruitment-interview-panels": {
        "model": hr_models.RecruitmentInterviewPanel,
        "title": "Recruitment Interview Panels",
        "singular": "Interview Scorecard Panel",
        "columns": [("name", "Panel"), ("application", "Application"), ("template", "Scorecard"), ("status", "Status")],
        "search": ["name", "application__candidate__name", "template__name"],
        "form_fields": ["company", "application", "interview", "template", "name", "panel_chair", "shared_note"],
        "select_related": ["company", "application__candidate", "application__job_position", "interview", "template", "panel_chair"],
        "workflow": {
            "finalize": {"label": "Finalize Panel", "from": ["ready_for_review"], "to": "finalized", "primary": True, "handler": transition_interview_panel},
            "cancel": {"label": "Cancel Panel", "from": ["draft", "waiting_inputs", "ready_for_review"], "to": "cancelled", "reason_label": "Cancellation reason", "handler": transition_interview_panel},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"finalized", "cancelled"},
        "deletable": False,
    },
    "recruitment-panel-criteria": {
        "model": hr_models.RecruitmentInterviewPanelCriterion,
        "title": "Interview Panel Criteria",
        "singular": "Panel Criterion",
        "columns": [("panel", "Panel"), ("sequence", "Sequence"), ("label", "Criterion"), ("weight", "Weight"), ("is_required", "Required")],
        "search": ["label", "panel__name"],
        "form_fields": ["company", "panel", "sequence", "label", "weight", "minimum_score", "is_required", "rubric"],
        "select_related": ["company", "panel"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "recruitment-panel-members": {
        "model": hr_models.RecruitmentInterviewPanelMember,
        "title": "Interview Panel Members",
        "singular": "Panel Member",
        "columns": [("panel", "Panel"), ("interviewer", "Interviewer"), ("is_required", "Required"), ("participation_status", "Participation")],
        "search": ["panel__name", "interviewer__username"],
        "form_fields": ["company", "panel", "interviewer", "is_required", "participation_status", "participation_reason"],
        "select_related": ["company", "panel", "interviewer"],
        "deletable": False,
    },
    "recruitment-interview-evaluations": {
        "model": hr_models.RecruitmentInterviewEvaluation,
        "title": "Interviewer Evaluations",
        "singular": "Interviewer Evaluation",
        "columns": [("panel", "Panel"), ("member", "Interviewer"), ("recommendation", "Recommendation"), ("status", "Status")],
        "search": ["panel__name", "member__interviewer__username", "overall_note"],
        "form_fields": ["company", "panel", "member", "recommendation", "overall_note"],
        "select_related": ["company", "panel", "member__interviewer"],
        "workflow": {
            "submit": {"label": "Submit Evaluation", "from": ["draft"], "to": "submitted", "primary": True, "handler": transition_interview_evaluation},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"submitted"},
        "deletable": False,
    },
    "recruitment-evaluation-lines": {
        "model": hr_models.RecruitmentInterviewEvaluationLine,
        "title": "Interview Evaluation Lines",
        "singular": "Evaluation Line",
        "columns": [("evaluation", "Evaluation"), ("criterion", "Criterion"), ("score", "Score"), ("score_state", "State")],
        "search": ["evaluation__panel__name", "criterion__label", "note"],
        "form_fields": ["company", "evaluation", "criterion", "score", "score_state", "note"],
        "select_related": ["company", "evaluation__panel", "criterion"],
        "deletable": False,
    },
})

HR_DETAIL_ENTITY_CONFIG.update({
    "cash-advance-disbursements": {
        "model": hr_models.CashAdvanceDisbursement,
        "title": "Cash Advance Disbursements",
        "singular": "Cash Advance Disbursement",
        "columns": [("advance", "Cash Advance"), ("amount", "Amount"), ("method", "Method"), ("disbursement_date", "Date"), ("reference", "Reference"), ("status", "Status")],
        "search": ["advance__number", "reference"],
        "form_fields": ["advance", "amount", "method", "disbursement_date", "reference", "notes"],
        "select_related": ["advance__employee", "actor"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "cash-advance-returns": {
        "model": hr_models.CashAdvanceReturn,
        "title": "Cash Advance Returns",
        "singular": "Cash Advance Return",
        "columns": [("advance", "Cash Advance"), ("amount", "Amount"), ("return_date", "Date"), ("reference", "Reference"), ("status", "Status")],
        "search": ["advance__number", "reference"],
        "form_fields": ["advance", "amount", "return_date", "reference", "notes"],
        "select_related": ["advance__employee", "actor"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "travel-request-lines": {
        "model": hr_models.TravelRequestLine,
        "title": "Travel Request Lines",
        "singular": "Travel Request Line",
        "columns": [("request", "Travel Request"), ("category", "Category"), ("description", "Description"), ("quantity", "Quantity"), ("unit_amount", "Unit Amount"), ("subtotal", "Subtotal")],
        "search": ["request__number", "category", "description"],
        "form_fields": ["request", "category", "description", "quantity", "unit_amount", "receipt_required"],
        "select_related": ["request__employee"],
    },
    "expense-claim-attachments": {
        "model": hr_models.HRExpenseClaimAttachment,
        "title": "Expense Claim Attachments",
        "singular": "Expense Claim Attachment",
        "columns": [("expense", "Expense"), ("line", "Line"), ("name", "File"), ("content_type", "Type"), ("file_size", "Bytes"), ("uploaded_at", "Uploaded")],
        "search": ["expense__reference", "name"],
        "form_fields": ["expense", "line", "name", "content_type", "file_content"],
        "select_related": ["expense__employee", "line", "uploaded_by"],
        "creatable": False,
        "editable": False,
        "deletable": False,
        "defer": ["file_content"],
    },
    "expense-claim-tax-lines": {
        "model": hr_models.HRExpenseClaimTaxLine,
        "title": "Expense Claim Tax Lines",
        "singular": "Expense Tax Line",
        "columns": [("expense", "Expense"), ("code", "Tax Code"), ("jurisdiction", "Jurisdiction"), ("rate", "Rate"), ("base_amount", "Tax Base"), ("tax_amount", "Tax Amount")],
        "search": ["expense__reference", "code", "jurisdiction"],
        "form_fields": ["expense", "code", "rate", "base_amount", "jurisdiction"],
        "select_related": ["expense__employee"],
    },
    "expense-reimbursements": {
        "model": hr_models.HRExpenseReimbursement,
        "title": "Expense Reimbursements",
        "singular": "Expense Reimbursement",
        "columns": [("expense", "Expense"), ("amount", "Amount"), ("method", "Method"), ("status", "Status"), ("reference", "Reference"), ("payment_date", "Paid At")],
        "search": ["expense__reference", "reference"],
        "form_fields": ["expense", "amount", "method", "reference", "notes"],
        "select_related": ["expense__employee", "actor"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "employee-loan-request-history": {
        "model": hr_models.EmployeeLoanRequestHistory,
        "title": "Employee Loan Request History",
        "singular": "Loan Request History",
        "columns": [("request", "Loan Request"), ("from_status", "From"), ("to_status", "To"), ("action", "Action"), ("actor", "Actor"), ("occurred_at", "Occurred")],
        "search": ["request__number", "action", "reason"],
        "form_fields": [],
        "select_related": ["request__employee", "actor"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "employee-loan-schedule-snapshots": {
        "model": hr_models.EmployeeLoanScheduleSnapshot,
        "title": "Employee Loan Schedule Snapshots",
        "singular": "Loan Schedule Snapshot",
        "columns": [("request", "Loan Request"), ("version", "Version"), ("calculation_method", "Calculation"), ("principal", "Principal"), ("total_interest", "Interest"), ("total_repayment", "Total"), ("generated_at", "Generated")],
        "search": ["request__number", "calculation_method"],
        "form_fields": [],
        "select_related": ["request__employee", "generated_by"],
        "creatable": False,
        "editable": False,
        "deletable": False,
        "defer": ["schedule"],
    },
    "hr-country-policies": {
        "model": hr_models.HRCountryPolicyProfile,
        "title": "HR Country Policies",
        "singular": "HR Country Policy",
        "columns": [("company", "Company"), ("country_code", "Country"), ("effective_date", "Effective Date"), ("active", "Active")],
        "search": ["company__name", "country_code"],
        "form_fields": ["company", "country_code", "effective_date", "active", "policy_settings"],
        "select_related": ["company"],
    },
})

HR_DETAIL_ENTITY_CONFIG.update({
    "live-tracking-policies": {
        "model": hr_models.LiveTrackingPolicy,
        "title": "Live Tracking Policies",
        "singular": "Live Tracking Policy",
        "columns": [("company", "Company"), ("name", "Policy"), ("active", "Active"), ("require_active_attendance", "Requires Check In"), ("auto_stop_on_checkout", "Auto Stop on Checkout")],
        "search": ["company__name", "name"],
        "form_fields": [
            "company", "name", "active", "require_active_attendance", "require_purpose",
            "auto_stop_on_checkout", "foreground_interval_seconds", "background_interval_seconds",
            "stale_after_seconds", "min_accuracy_meters", "accuracy_mode",
        ],
        "select_related": ["company"],
    },
    "live-tracking-locations": {
        "model": hr_models.LiveTrackingLocation,
        "title": "Live Tracking Locations",
        "singular": "Live Tracking Location",
        "columns": [("session", "Session"), ("employee", "Employee"), ("ping_time", "Ping Time"), ("latitude", "Latitude"), ("longitude", "Longitude"), ("accuracy_meters", "Accuracy"), ("is_low_accuracy", "Low Accuracy"), ("is_mock_location", "Mock Location")],
        "search": ["employee__employee_id", "employee__name", "address"],
        "form_fields": [
            "session", "employee", "company", "policy", "client_event_id", "ping_time", "received_at",
            "latitude", "longitude", "accuracy_meters", "altitude_meters", "speed_mps", "heading_degrees",
            "battery_level", "is_mock_location", "is_low_accuracy", "app_state", "source", "address", "raw_payload",
        ],
        "select_related": ["session", "employee", "company", "policy"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
})

HR_DETAIL_ENTITY_CONFIG.update({
    "leave-opening-balances": {
        "model": hr_models.LeaveOpeningBalance,
        "title": "Leave Opening Balances",
        "singular": "Leave Opening Balance",
        "columns": [("employee", "Employee"), ("leave_type", "Leave Type"), ("year", "Year"), ("balance_days", "Available"), ("opening_used", "Previously Used"), ("status", "Status")],
        "search": ["employee__employee_id", "employee__name", "leave_type__name"],
        "form_fields": ["employee", "leave_type", "year", "balance_days", "opening_used", "cutoff_date", "expiry_date", "notes"],
        "select_related": ["employee", "leave_type"],
        "workflow": {"finalize": {"label": "Finalize Opening Balance", "from": ["draft"], "to": "finalized", "primary": True, "handler": _leave_opening_balance_handler}},
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"finalized", "locked"},
        "delete_blocker": _leave_opening_balance_delete_blocker,
    },
    "leave-movements": {
        "model": hr_models.LeaveMovement,
        "title": "Leave Movements",
        "singular": "Leave Movement",
        "columns": [("movement_date", "Date"), ("employee", "Employee"), ("leave_type", "Leave Type"), ("movement_type", "Type"), ("days", "Days")],
        "search": ["employee__employee_id", "employee__name", "leave_type__name", "reference"],
        "form_fields": ["employee", "leave_type", "movement_date", "movement_type", "days", "reference", "notes"],
        "select_related": ["employee", "leave_type"],
        "creatable": False, "editable": False, "deletable": False,
    },
    "leave-buckets": {
        "model": hr_models.LeaveBucket,
        "title": "Leave Count Buckets",
        "singular": "Leave Count Bucket",
        "columns": [("employee", "Employee"), ("leave_type", "Leave Type"), ("original_days", "Granted"), ("consumed_days", "Consumed"), ("forfeited_days", "Forfeited"), ("remaining_days", "Remaining"), ("expiry_date", "Expires"), ("status", "Status")],
        "search": ["employee__employee_id", "employee__name", "leave_type__name", "cycle_key"],
        "form_fields": ["employee", "leave_type", "allocation", "year", "source", "cycle_key", "original_days", "consumed_days", "forfeited_days", "start_valid_date", "expiry_date", "status"],
        "select_related": ["employee", "leave_type", "allocation"],
        "creatable": False, "editable": False, "deletable": False,
    },
    "leave-bucket-consumptions": {
        "model": hr_models.LeaveBucketConsumption,
        "title": "Leave Bucket Consumption",
        "singular": "Leave Bucket Consumption",
        "columns": [("leave_request", "Leave Request"), ("bucket", "Bucket"), ("days", "Days"), ("reversed_at", "Reversed At")],
        "search": ["leave_request__employee__employee_id", "leave_request__employee__name", "bucket__cycle_key"],
        "form_fields": ["leave_request", "bucket", "days", "reversed_at"],
        "select_related": ["leave_request__employee", "bucket__employee", "bucket__leave_type"],
        "creatable": False, "editable": False, "deletable": False,
    },
    "leave-encashments": {
        "model": hr_models.LeaveEncashment,
        "title": "Leave Encashments",
        "singular": "Leave Encashment",
        "columns": [("reference", "Reference"), ("request_date", "Date"), ("employee", "Employee"), ("leave_type", "Leave Type"), ("days", "Days"), ("amount", "Amount"), ("status", "Status")],
        "search": ["reference", "employee__employee_id", "employee__name", "leave_type__name"],
        "form": LeaveEncashmentForm,
        "select_related": ["employee", "leave_type", "approver"],
        "workflow": {
            "submit": {"label": "Submit", "from": ["draft"], "to": "submitted", "primary": True, "handler": _leave_encashment_handler},
            "approve": {"label": "Approve", "from": ["submitted"], "to": "approved", "primary": True, "handler": _leave_encashment_handler},
            "reject": {"label": "Refuse", "from": ["submitted"], "to": "rejected", "handler": _leave_encashment_handler},
            "cancel": {"label": "Cancel", "from": ["draft", "submitted", "approved", "waiting_for_payroll"], "to": "cancelled", "handler": _leave_encashment_handler},
            "assign-payroll": {"label": "Assign to Payroll", "from": ["approved"], "to": "waiting_for_payroll", "handler": _leave_encashment_handler},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"submitted", "approved", "waiting_for_payroll", "payroll_generated", "rejected", "cancelled"},
        "deletable": False,
    },
    "leave-encashment-buckets": {
        "model": hr_models.LeaveEncashmentBucket,
        "title": "Encashment Bucket Reservations",
        "singular": "Encashment Bucket Reservation",
        "columns": [("encashment", "Encashment"), ("bucket", "Bucket"), ("days", "Days"), ("status", "Status"), ("posted_at", "Posted"), ("reversed_at", "Reversed")],
        "search": ["encashment__reference", "encashment__employee__employee_id", "encashment__employee__name"],
        "form_fields": ["encashment", "bucket", "days", "status", "posted_at", "reversed_at"],
        "select_related": ["encashment__employee", "bucket__employee", "bucket__leave_type"],
        "creatable": False, "editable": False, "deletable": False,
    },
})

HR_DETAIL_ENTITY_CONFIG["leave-structures"].update({
    "title": "Leave Structures",
    "singular": "Leave Structure",
    "columns": [("code", "Code"), ("name", "Structure"), ("company", "Company"), ("active", "Active")],
    "search": ["code", "name"],
    "form_fields": ["company", "code", "name", "active"],
    "select_related": ["company"],
})

HR_DETAIL_ENTITY_CONFIG["leave-structure-lines"].update({
    "title": "Leave Structure Lines",
    "singular": "Leave Structure Line",
    "columns": [
        ("leave_structure", "Structure"), ("leave_type", "Leave Type"),
        ("entitlement_days", "Entitlement"), ("carry_forward_days", "Carry Forward"),
        ("minimum_service_months", "Minimum Service (Months)"),
    ],
    "search": ["leave_structure__code", "leave_structure__name", "leave_type__code", "leave_type__name"],
    "form_fields": ["leave_structure", "leave_type", "entitlement_days", "carry_forward_days", "minimum_service_months"],
    "select_related": ["company", "leave_structure", "leave_type"],
})

HR_DETAIL_ENTITY_CONFIG["employee-leave-structure-assignments"].update({
    "title": "Employee Leave Structure Assignments",
    "singular": "Employee Leave Structure Assignment",
    "columns": [("employee", "Employee"), ("leave_structure", "Structure"), ("active", "Active")],
    "search": ["employee__employee_id", "employee__name", "leave_structure__code", "leave_structure__name"],
    "form_fields": ["employee", "leave_structure", "active"],
    "select_related": ["company", "employee", "leave_structure"],
    "deletable": False,
})

HR_DETAIL_ENTITY_CONFIG["overtime"].update({
    "title": "Manage Overtimes",
    "singular": "Overtime",
    "columns": [
        ("reference", "Reference"),
        ("employee", "Employee"),
        ("department", "Department"),
        ("overtime_type", "Overtime Type"),
        ("date_from", "Date From"),
        ("date_to", "Date To"),
        ("planned_hours", "Planned Hours"),
        ("actual_hours", "Actual Hours"),
        ("total_overtime_fee", "Total Overtime Fee"),
        ("status", "Status"),
    ],
    "search": [
        "reference", "employee__employee_id", "employee__name", "employee__department",
    ],
    "form": OvertimeRequestForm,
    "select_related": ["employee", "company", "overtime_rule", "request_by", "approver"],
    "create_handler": overtime_create,
    "edit_handler": overtime_workspace,
    "allow_readonly_detail": True,
    "list_filter_builder": filter_overtime_list,
    "list_filter_template": "hr/_overtime_list_filters.html",
    "list_metrics_builder": overtime_list_metrics,
    "view_modes": ("list", "form"),
    "page_size": 80,
})

HR_DETAIL_ENTITY_CONFIG["overtime-rules"].update({
    "title": "Overtime Rules",
    "singular": "Overtime Rule",
    "columns": [
        ("name", "Rule Name"),
        ("code", "Code"),
        ("company", "Company"),
        ("compensation_method", "Compensation Method"),
        ("minimum_time", "Minimum Time (Minutes)"),
        ("use_ot_limitation", "With Limitation"),
    ],
    "search": ["name", "code", "company__name", "company__code"],
    "form": OvertimeRuleForm,
    "form_fields": OvertimeRuleForm.Meta.fields,
    "select_related": ["company"],
    "create_handler": overtime_rule_create,
    "edit_handler": overtime_rule_workspace,
    "allow_readonly_detail": True,
    "list_filter_builder": filter_overtime_rule_list,
    "list_filter_template": "hr/_overtime_rule_list_filters.html",
    "view_modes": ("list", "form"),
    "page_size": 80,
})

HR_DETAIL_ENTITY_CONFIG["work-patterns"].update({
    "title": "Work Patterns",
    "singular": "Work Pattern",
    "columns": [
        ("code", "Code"),
        ("name", "Pattern"),
        ("calendar", "Calendar"),
        ("overtime_rule", "Overtime Rule"),
        ("cycle_days", "Cycle Days"),
        ("active", "Active"),
    ],
    "search": ["code", "name", "calendar__name", "overtime_rule__name", "pattern"],
    "form_fields": [
        "company",
        "calendar",
        "overtime_rule",
        "code",
        "name",
        "pattern",
        "cycle_days",
        "active",
    ],
    "select_related": ["company", "calendar", "overtime_rule"],
})

HR_DETAIL_ENTITY_CONFIG["attendance"].update({
    "title": "Employee Attendance",
    "singular": "Employee Attendance",
    "columns": [
        ("employee", "Employee"),
        ("company", "Company"),
        ("attendance_date", "Working Date"),
        ("check_in_at", "Check In"),
        ("check_out_at", "Check Out"),
        ("break_check_in", "Break Check In"),
        ("break_check_out", "Break Check Out"),
        ("primary_status", "Primary Status"),
    ],
    "search": [
        "employee__employee_id",
        "employee__name",
        "employee__company__code",
        "employee__company__name",
    ],
    "form": EmployeeAttendanceForm,
    "form_fields": EmployeeAttendanceForm.Meta.fields,
    "select_related": [
        "employee__company",
        "employee__department_record",
        "employee__job_position",
        "employee__work_location",
        "calculation__schedule",
        "calculation__shift",
        "calculation__check_in_work_location",
        "calculation__check_out_work_location",
    ],
    "prefetch_related": [
        "status_lines__status_definition",
        "status_lines__formula_rule",
    ],
    "creatable": False,
    "editable": False,
    "deletable": False,
    "selectable": False,
    "allow_readonly_detail": True,
    "view_modes": ("list", "form"),
    "list_filter_builder": filter_attendance_list,
    "list_context_builder": attendance_list_context,
    "list_filter_template": "hr/_attendance_list_filters.html",
    "detail_context": attendance_detail_context,
})

HR_DETAIL_ENTITY_CONFIG["raw-attendance"].update({
    "title": "Raw Attendance",
    "singular": "Raw Attendance Event",
    "columns": [
        ("employee", "Employee"),
        ("company", "Company"),
        ("attendance_time", "Attendance Time"),
        ("attendance_source", "Attendance Source"),
        ("attendance_break", "Attendance Break"),
        ("attendance_address", "Attendance Address"),
        ("event_type", "Event"),
        ("source", "Source"),
        ("approval_status", "Approval"),
        ("state", "State"),
        ("retry_count", "Retry Count"),
        ("last_processed_at", "Last Processed At"),
        ("last_error_code", "Last Error Code"),
    ],
    "search": [
        "employee__employee_id",
        "employee__name",
        "employee__company__code",
        "employee__company__name",
        "source",
        "device_identifier",
        "source_event_key",
        "work_location__name",
        "last_error_code",
        "processing_error",
    ],
    "form": RawAttendanceForm,
    "form_fields": RawAttendanceForm.Meta.fields,
    "select_related": ["employee__company", "work_location", "approval_by"],
    "defer": ["face_image_content"],
    "list_columns_builder": raw_attendance_list_columns,
    "list_filter_builder": filter_raw_attendance_list,
    "list_filter_template": "hr/_raw_attendance_filters.html",
    "view_modes": ("list", "form"),
    "post_edit_handler": edit_raw_attendance,
    "list_context_builder": raw_attendance_list_context,
    "deletable": raw_attendance_deletable,
    "workflow_field": "approval_status",
    "workflow_locked_statuses": {
        hr_models.RawAttendance.ApprovalStatus.APPROVED,
        hr_models.RawAttendance.ApprovalStatus.REJECTED,
    },
    "workflow": {
        "approve-punch": {
            "label": "Approve Punch",
            "from": [hr_models.RawAttendance.ApprovalStatus.PENDING],
            "to": hr_models.RawAttendance.ApprovalStatus.APPROVED,
            "primary": True,
            "handler": lambda instance, actor: transition_raw_attendance(
                instance, "approve-punch", actor
            ),
        },
        "reject-punch": {
            "label": "Reject Punch",
            "from": [hr_models.RawAttendance.ApprovalStatus.PENDING],
            "to": hr_models.RawAttendance.ApprovalStatus.REJECTED,
            "request_fields": {"reason": "reason"},
            "handler": lambda instance, actor, reason=None: transition_raw_attendance(
                instance, "reject-punch", actor, reason=reason or ""
            ),
        },
        "process": {
            "label": "Process Day",
            "from": [
                hr_models.RawAttendance.ApprovalStatus.APPROVED,
                hr_models.RawAttendance.ApprovalStatus.NOT_REQUIRED,
            ],
            "to": hr_models.RawAttendance.ApprovalStatus.APPROVED,
            "primary": True,
            "available": lambda instance: not instance.processed,
            "success_message": "Raw punches processed into one daily attendance record.",
            "handler": lambda instance, actor: transition_raw_attendance(
                instance, "process", actor
            ),
        },
        "reset-to-pending": {
            "label": "Reset to Pending",
            "from": [
                hr_models.RawAttendance.ApprovalStatus.APPROVED,
                hr_models.RawAttendance.ApprovalStatus.NOT_REQUIRED,
            ],
            "to": hr_models.RawAttendance.ApprovalStatus.APPROVED,
            "preserve_status": True,
            "available": lambda instance: instance.state in {
                hr_models.RawAttendance.State.FAILED,
                hr_models.RawAttendance.State.PROCESSED,
            },
            "handler": reset_raw_attendance_to_pending,
        },
    },
})

HR_DETAIL_ENTITY_CONFIG["face-recognition-profiles"].update({
    "defer": ["face_image_content", "face_descriptor"],
})

HR_DETAIL_ENTITY_CONFIG["attendance-change-requests"].update({
    "title": "Employee Attendance Change",
    "singular": "Attendance Change Request",
    "columns": [
        ("reference", "Reference"),
        ("employee", "Employee"),
        ("attendance_date", "Date From"),
        ("date_end", "Date To"),
        ("requester", "Requester"),
        ("status", "Status"),
    ],
    "search": ["reference", "employee__employee_id", "employee__name", "reason"],
    "form": AttendanceChangeRequestForm,
    "form_fields": AttendanceChangeRequestForm.Meta.fields,
    "select_related": [
        "employee__company",
        "company",
        "requester",
        "approver",
        "approved_by",
        "rejected_by",
    ],
    "view_modes": ("list", "form"),
    "create_handler": create_attendance_change_request,
    "post_edit_handler": edit_attendance_change_request,
    "form_preparer": prepare_attendance_change_request_form,
    "detail_context": attendance_change_detail_context,
    "workflow": {
        "submit": {
            "label": "Submit",
            "from": ["draft"],
            "to": "submitted",
            "primary": True,
            "handler": submit_attendance_change_request,
        },
        "approve": {
            "label": "Approve",
            "from": ["submitted"],
            "to": "approved",
            "primary": True,
            "handler": approve_attendance_change_request,
        },
        "reject": {
            "label": "Reject",
            "from": ["submitted"],
            "to": "rejected",
            "handler": reject_attendance_change_request,
            "request_fields": {"reason": "reason"},
        },
        "cancel": {
            "label": "Cancel",
            "from": ["submitted"],
            "to": "cancelled",
            "handler": cancel_attendance_change_request,
        },
    },
    "workflow_locked_statuses": {"submitted", "approved", "rejected", "cancelled"},
})

HR_DETAIL_ENTITY_CONFIG["attendance-recomputes"].update({
    "title": "Recompute Attendance",
    "singular": "Recompute Log",
    "columns": [
        ("reference", "Name"),
        ("state", "State"),
        ("trigger_type", "Trigger Type"),
        ("company", "Company"),
        ("date_from", "Date From"),
        ("date_to", "Date To"),
        ("scope_type", "Scope Type"),
        ("total_record", "Total Records"),
        ("created_by", "Created By"),
        ("requested_at", "Requested At"),
    ],
    "search": ["reference", "company__name", "created_by__username"],
    "form": AttendanceRecomputeForm,
    "form_fields": AttendanceRecomputeForm.Meta.fields,
    "select_related": ["company", "branch", "created_by", "applied_by"],
    "prefetch_related": ["employees", "departments", "job_positions", "work_locations"],
    "view_modes": ("list", "form"),
    "create_handler": create_attendance_recompute,
    "detail_context": attendance_recompute_detail_context,
    "workflow_field": "state",
    "workflow": {
        "apply-all": {
            "label": "Apply All",
            "from": [hr_models.AttendanceRecompute.State.READY_FOR_REVIEW],
            "to": hr_models.AttendanceRecompute.State.APPLIED,
            "primary": True,
            "handler": apply_all_recompute,
        },
        "reject-all": {
            "label": "Reject All",
            "from": [
                hr_models.AttendanceRecompute.State.READY_FOR_REVIEW,
                hr_models.AttendanceRecompute.State.PROCESSING,
                hr_models.AttendanceRecompute.State.FAILED,
            ],
            "to": hr_models.AttendanceRecompute.State.REJECTED,
            "handler": reject_all_recompute,
        },
    },
    "workflow_locked_statuses": {hr_models.AttendanceRecompute.State.APPLIED},
    "list_exact_filters": {
        "state": {value for value, _label in hr_models.AttendanceRecompute.State.choices},
    },
    "deletable": True,
    "delete_blocker": lambda instance: (
        "Recompute Log can only be deleted while it is in Draft status."
        if instance.state != hr_models.AttendanceRecompute.State.DRAFT else ""
    ),
})

HR_DETAIL_ENTITY_CONFIG["attendance-recompute-transactions"].update({
    "title": "Recompute Transactions",
    "singular": "Recompute Transaction",
    "columns": [
        ("employee", "Employee"),
        ("attendance_date", "Attendance Date"),
        ("raw_count", "Raw Count"),
        ("previous_status", "Previous State"),
        ("proposed_check_in", "In"),
        ("proposed_check_out", "Out"),
        ("proposed_worked_hours", "Hours"),
        ("proposed_attendance_status", "New Status"),
        ("outcome", "Outcome"),
        ("excluded", "Excluded"),
    ],
    "search": ["employee__employee_id", "employee__name", "processing_note", "error_message"],
    "select_related": ["recompute", "employee", "previous_attendance", "applied_attendance"],
    "creatable": False,
    "editable": False,
    "deletable": False,
    "selectable": False,
    "workflow": {
        "exclude": {
            "label": "Exclude",
            "from": ["pending", "failed", "rejected"],
            "to": "pending",
            "success_statuses": ["failed", "rejected"],
            "handler": exclude_recompute_transaction,
        },
        "include": {
            "label": "Include",
            "from": ["pending", "failed", "rejected"],
            "to": "pending",
            "success_statuses": ["failed", "rejected"],
            "handler": include_recompute_transaction,
        },
        "apply": {
            "label": "Apply",
            "from": [hr_models.AttendanceRecomputeTransaction.Status.PENDING],
            "to": hr_models.AttendanceRecomputeTransaction.Status.APPLIED,
            "handler": apply_recompute_transaction,
        },
        "reject": {
            "label": "Reject",
            "from": [
                hr_models.AttendanceRecomputeTransaction.Status.PENDING,
                hr_models.AttendanceRecomputeTransaction.Status.FAILED,
            ],
            "to": hr_models.AttendanceRecomputeTransaction.Status.REJECTED,
            "handler": reject_recompute_transaction,
        },
    },
})

HR_DETAIL_ENTITY_CONFIG["employee-disciplinary"].update({
    "title": "Employee Disciplinary",
    "singular": "Disciplinary Case",
    "columns": [
        ("reference", "Disciplinary Number"),
        ("employee", "Employee"),
        ("department", "Department"),
        ("stage", "Stage"),
        ("incident_date", "Disciplined Date"),
        ("expiry_date", "Valid Until"),
        ("company", "Company"),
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
        ("reference", "Contract Reference"), ("employee", "Employee"),
        ("job_position", "Job Position"), ("branch", "Branch"),
        ("status", "Status"), ("company", "Company"),
    ],
    "search": [
        "number", "employee__employee_id", "employee__name",
        "job_position__name", "branch__name", "contract_type_record__name", "status",
    ],
    "form": EmploymentContractForm,
    "select_related": [
        "company", "employee", "contract_type_record", "department", "job_position",
        "branch", "manager", "work_location", "salary_package", "pesangon_package",
        "letter_template", "previous_contract", "career_transition_request",
    ],
    "create_handler": contract_create,
    "edit_handler": contract_workspace,
    "attachment_download_handler": contract_attachment_download,
    "list_metrics_builder": contract_list_metrics,
    "list_filter_builder": filter_contract_list,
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
        ("name", "Name"), ("lifecycle", "Checklist Type"),
        ("activity_type", "Activity Type"),
        ("responsible_user", "Responsible User"), ("company", "Company"),
    ],
    "search": ["name", "description", "responsible_role", "responsible_user__username"],
    "form": EmployeeChecklistForm,
    "form_fields": EmployeeChecklistForm.Meta.fields,
    "select_related": ["company", "responsible_user"],
})

HR_DETAIL_ENTITY_CONFIG["onboarding-checklists"].update({
    "title": "Employee Onboarding Checklists",
    "singular": "Employee Onboarding Checklist",
    "columns": [("name", "Name"), ("departments_display", "Department")],
    "search": ["name", "departments__name"],
    "form": OnboardingChecklistForm,
    "form_fields": OnboardingChecklistForm.Meta.fields,
    "select_related": ["company"],
    "prefetch_related": ["departments", "checklist_lines"],
    "list_filter_builder": _onboarding_checklist_list,
    "auto_smart_actions": False,
})

HR_DETAIL_ENTITY_CONFIG["offboarding-checklists"].update({
    "title": "Employee Offboarding Checklists",
    "singular": "Employee Offboarding Checklist",
    "columns": [("name", "Name"), ("departments_display", "Department")],
    "search": ["name", "departments__name"],
    "form": OffboardingChecklistForm,
    "form_fields": OffboardingChecklistForm.Meta.fields,
    "select_related": ["company"],
    "prefetch_related": ["departments", "checklist_lines"],
    "list_filter_builder": _offboarding_checklist_list,
    "auto_smart_actions": False,
})

HR_DETAIL_ENTITY_CONFIG["employee-onboarding"].update({
    "title": "Employee Onboarding",
    "singular": "Onboarding Process",
    "columns": [
        ("code", "Code"), ("employee", "Employee"),
        ("department", "Department"), ("responsible_user", "Responsible User"),
        ("template_checklist", "Template Checklist"),
        ("overall_progress", "Overall Progress"), ("status", "State"),
    ],
    "search": ["employee__employee_id", "employee__name", "owner__username"],
    "form": EmployeeOnboardingForm,
    "form_fields": [
        "employee", "start_date", "end_date", "owner", "checklist_template",
        "checklist_weight", "asset_checklist_weight", "elearning_weight",
        "training_weight", "notes",
    ],
    "select_related": [
        "employee", "employee__company", "employee__department_record",
        "employee__supervisor", "owner", "checklist_template",
    ],
    "workflow": {
        "submit": {
            "label": "Submit", "from": [hr_models.LifecycleStatus.DRAFT],
            "to": "submitted", "primary": True,
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "submit", actor),
        },
        "run": {
            "label": "Run Onboarding", "from": [hr_models.LifecycleStatus.SUBMITTED],
            "to": hr_models.LifecycleStatus.CONFIRM, "primary": True,
            "confirmation_message": lambda instance: (
                "Current date is earlier than the configured start date. Start now?"
                if instance.start_date > timezone.localdate() else ""
            ),
            "request_fields": {"confirm_early": "confirm_early"},
            "handler": lambda instance, actor, confirm_early=None: transition_lifecycle_process(
                instance, "run", actor, confirm_early=confirm_early
            ),
        },
        "complete": {
            "label": "Complete", "from": [hr_models.LifecycleStatus.CONFIRM],
            "to": hr_models.LifecycleStatus.COMPLETED,
            "confirmation_message": "Are you sure you want to complete this onboarding?",
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "complete", actor),
        },
        "cancel": {
            "label": "Cancel", "from": [
                hr_models.LifecycleStatus.SUBMITTED,
                hr_models.LifecycleStatus.CONFIRM,
                hr_models.LifecycleStatus.OVERDUE,
            ], "to": hr_models.LifecycleStatus.CANCELLED,
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "cancel", actor),
        },
    },
    "workflow_locked_statuses": {
        hr_models.LifecycleStatus.SUBMITTED,
        hr_models.LifecycleStatus.CONFIRM,
        hr_models.LifecycleStatus.OVERDUE,
        hr_models.LifecycleStatus.COMPLETED,
        hr_models.LifecycleStatus.CANCELLED,
    },
    "delete_blocker": lambda instance: (
        "Only a Draft employee onboarding can be deleted."
        if instance.status != hr_models.LifecycleStatus.DRAFT else ""
    ),
    "detail_context": _lifecycle_detail_context,
    "allow_readonly_detail": True,
})

HR_DETAIL_ENTITY_CONFIG["employee-offboarding"].update({
    "title": "Employee Offboarding",
    "singular": "Offboarding Process",
    "columns": [
        ("code", "Code"), ("employee", "Employee"),
        ("department", "Department"), ("responsible_user", "Responsible User"),
        ("template_checklist", "Template Checklist"),
        ("overall_progress", "Overall Progress"), ("status", "State"),
    ],
    "search": ["employee__employee_id", "employee__name", "owner__username", "reason"],
    "form": EmployeeOffboardingForm,
    "form_fields": [
        "employee", "start_date", "last_working_date", "owner", "checklist_template",
        "checklist_weight", "asset_checklist_weight", "exit_interview_weight",
        "notes",
    ],
    "select_related": [
        "employee", "employee__company", "employee__department_record",
        "employee__supervisor", "owner", "checklist_template",
    ],
    "workflow": {
        "submit": {
            "label": "Submit", "from": [hr_models.LifecycleStatus.DRAFT],
            "to": "submitted", "primary": True,
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "submit", actor),
        },
        "run": {
            "label": "Run Offboarding", "from": [hr_models.LifecycleStatus.SUBMITTED],
            "to": hr_models.LifecycleStatus.CONFIRM, "primary": True,
            "confirmation_message": lambda instance: (
                "Current date is earlier than the configured start date. Start now?"
                if instance.start_date > timezone.localdate() else ""
            ),
            "request_fields": {"confirm_early": "confirm_early"},
            "handler": lambda instance, actor, confirm_early=None: transition_lifecycle_process(
                instance, "run", actor, confirm_early=confirm_early
            ),
        },
        "complete": {
            "label": "Complete", "from": [hr_models.LifecycleStatus.CONFIRM, hr_models.LifecycleStatus.OVERDUE],
            "to": hr_models.LifecycleStatus.COMPLETED,
            "confirmation_message": "Are you sure you want to complete this offboarding?",
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "complete", actor),
        },
        "cancel": {
            "label": "Cancel", "from": [
                hr_models.LifecycleStatus.SUBMITTED,
                hr_models.LifecycleStatus.CONFIRM,
                hr_models.LifecycleStatus.OVERDUE,
            ], "to": hr_models.LifecycleStatus.CANCELLED,
            "handler": lambda instance, actor: transition_lifecycle_process(instance, "cancel", actor),
        },
    },
    "workflow_locked_statuses": {
        hr_models.LifecycleStatus.SUBMITTED,
        hr_models.LifecycleStatus.CONFIRM,
        hr_models.LifecycleStatus.OVERDUE,
        hr_models.LifecycleStatus.COMPLETED,
        hr_models.LifecycleStatus.CANCELLED,
    },
    "delete_blocker": lambda instance: (
        "Only a Draft employee offboarding can be deleted."
        if instance.status != hr_models.LifecycleStatus.DRAFT else ""
    ),
    "detail_context": _lifecycle_detail_context,
    "allow_readonly_detail": True,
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

if "job-positions" in HR_DETAIL_ENTITY_CONFIG:
    HR_DETAIL_ENTITY_CONFIG["job-positions"]["form_fields"] = [
        *HR_DETAIL_ENTITY_CONFIG["job-positions"].get("form_fields", []),
        "recruitment_pipeline",
    ]

HR_DETAIL_ENTITY_CONFIG["employee-lifecycle-tasks"].update({
    "title": "Employee Lifecycle Checklist Tasks",
    "singular": "Lifecycle Checklist Task",
    "columns": [
        ("name", "Task"), ("onboarding", "Onboarding"),
        ("offboarding", "Offboarding"), ("responsible_user", "Responsible User"),
        ("activity_type", "Activity Type"), ("deadline", "Deadline"),
        ("employee_confirmation", "Confirmation"), ("status", "Status"),
    ],
    "select_related": [
        "onboarding__employee", "offboarding__employee", "responsible_user", "template",
    ],
    "form_fields": [],
    "creatable": False,
    "deletable": False,
    "allow_readonly_detail": True,
    "workflow_locked_statuses": set(hr_models.EmployeeLifecycleTask.Status.values),
    "workflow": {
        "update-deadline": {
            "label": "Set Deadline",
            "from": [
                hr_models.EmployeeLifecycleTask.Status.NOT_COMPLETED,
                hr_models.EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION,
            ],
            "to": hr_models.EmployeeLifecycleTask.Status.NOT_COMPLETED,
            "date_label": "Deadline",
            "date_field_name": "deadline",
            "handler": lambda instance, actor, deadline=None: update_lifecycle_task_deadline(
                instance, actor, deadline=deadline
            ),
            "request_fields": {"deadline": "deadline"},
        },
        "confirm": {
            "label": "Confirm Task",
            "from": [hr_models.EmployeeLifecycleTask.Status.NOT_COMPLETED],
            "to": hr_models.EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION,
            "primary": True,
            "file_label": "Attachment",
            "file_field_name": "attachment",
            "handler": lambda instance, actor, attachment=None: confirm_lifecycle_task(
                instance, actor, attachment=attachment
            ),
            "request_file_fields": {"attachment": "attachment"},
        },
        "approve": {
            "label": "Approve",
            "from": [hr_models.EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION],
            "to": hr_models.EmployeeLifecycleTask.Status.COMPLETED,
            "primary": True,
            "optional_reason_label": "Feedback / Notes",
            "handler": lambda instance, actor, reason=None: review_lifecycle_task(
                instance, actor, approve=True, reason=reason
            ),
            "request_fields": {"reason": "reason"},
        },
        "reject": {
            "label": "Reject",
            "from": [hr_models.EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION],
            "to": hr_models.EmployeeLifecycleTask.Status.NOT_COMPLETED,
            "optional_reason_label": "Feedback / Notes",
            "handler": lambda instance, actor, reason=None: review_lifecycle_task(
                instance, actor, approve=False, reason=reason
            ),
            "request_fields": {"reason": "reason"},
        },
    },
})

HR_DETAIL_ENTITY_CONFIG["payroll-disbursements"].update({
    "creatable": False,
    "deletable": False,
    "workflow_locked_statuses": set(hr_models.PayrollDisbursement.Status.values),
    "workflow": {
        "confirm-payment": {
            "label": "Confirm Payment",
            "from": [hr_models.PayrollDisbursement.Status.GENERATED],
            "to": hr_models.PayrollDisbursement.Status.COMPLETED,
            "primary": True,
            "handler": transition_payroll_disbursement,
        },
    },
    "workflow_handler_receives_action": True,
    "columns": [
        ("reference", "Reference"), ("payroll_run", "Payroll Run"),
        ("amount", "Amount"), ("prepared_count", "Payslips"),
        ("payment_reference", "Payment Reference"), ("status", "Status"),
    ],
    "select_related": ["payroll_run"],
    "form_template": "hr/payroll_form.html",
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
        ("schedule_display", "Schedule"),
        ("requested_check_in", "Check In"), ("requested_check_out", "Check Out"),
        ("line_reason", "Reason"),
        ("attachment_name", "Attachment"),
    ],
    "form": AttendanceChangeRequestLineForm,
    "select_related": ["request", "request__employee"],
    "parent_request_filter": True,
    "parent_entity": "attendance-change-requests",
    "attachment_download_handler": attendance_change_line_attachment,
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

HR_DETAIL_ENTITY_CONFIG["payroll-period-lines"].update({
    "title": "Payslip Period Lines",
    "singular": "Payslip Period Line",
    "columns": [
        ("period", "Payslip Period"), ("year", "Year"), ("month", "Month"),
        ("date_start", "Start"), ("date_end", "End"), ("status", "Status"),
    ],
    "select_related": ["period", "period__company"],
    "workflow": {
        "open": {
            "label": "Open",
            "from": ["draft", "closed"],
            "to": "open",
            "primary": True,
            "handler": transition_payroll_period_line,
        },
        "close": {
            "label": "Close",
            "from": ["draft", "open"],
            "to": "closed",
            "handler": transition_payroll_period_line,
        },
    },
    "workflow_handler_receives_action": True,
    "workflow_locked_statuses": {"open", "closed"},
    "deletable": False,
})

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
        ("analysis_category", "Attendance Category"),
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

HR_DETAIL_ENTITY_CONFIG.update({
    "recruitment-pipelines": {
        "model": hr_models.RecruitmentPipeline,
        "title": "Recruitment Pipelines",
        "singular": "Recruitment Pipeline",
        "columns": [("code", "Code"), ("name", "Pipeline"), ("company", "Company"), ("active", "Active")],
        "search": ["code", "name"],
        "form_fields": ["company", "code", "name", "description", "active"],
        "select_related": ["company"],
    },
    "recruitment-stages": {
        "model": hr_models.RecruitmentStage,
        "title": "Recruitment Stages",
        "singular": "Recruitment Stage",
        "columns": [("pipeline", "Pipeline"), ("code", "Code"), ("name", "Stage"), ("sequence", "Sequence"), ("category", "Category"), ("assessment_required", "Assessment"), ("sla_days", "SLA Days"), ("active", "Active")],
        "search": ["code", "name", "pipeline__code"],
        "form_fields": ["pipeline", "code", "name", "sequence", "category", "is_initial", "assessment_required", "assessment_type", "passing_score", "sla_days", "active"],
        "select_related": ["pipeline"],
    },
    "recruitment-stage-assessments": {
        "model": hr_models.RecruitmentStageAssessment,
        "title": "Recruitment Stage Assessments",
        "singular": "Stage Assessment",
        "columns": [("stage", "Stage"), ("code", "Code"), ("name", "Assessment"), ("provider", "Provider"), ("assessment_type", "Type"), ("required", "Required"), ("active", "Active")],
        "search": ["code", "name", "provider", "stage__name"],
        "form_fields": ["stage", "code", "name", "provider", "assessment_type", "sequence", "required", "active", "configuration"],
        "select_related": ["stage", "stage__pipeline"],
    },
    "recruitment-stage-history": {
        "model": hr_models.RecruitmentStageHistory,
        "title": "Recruitment Stage History",
        "singular": "Stage History",
        "columns": [("application", "Application"), ("from_stage", "From"), ("to_stage", "To"), ("movement_type", "Movement"), ("source", "Source"), ("actor", "Actor"), ("entered_at", "Entered")],
        "search": ["application__candidate__name", "from_stage__name", "to_stage__name", "reason"],
        "form_fields": [],
        "select_related": ["company", "application__candidate", "from_stage", "to_stage", "actor"],
        "creatable": False,
        "editable": False,
        "deletable": False,
    },
    "recruitment-application-assessments": {
        "model": hr_models.RecruitmentApplicationAssessment,
        "title": "Recruitment Application Assessments",
        "singular": "Application Assessment",
        "columns": [("application", "Application"), ("stage", "Stage"), ("name", "Assessment"), ("provider", "Provider"), ("status", "Status"), ("score", "Score"), ("assigned_at", "Assigned")],
        "search": ["application__candidate__name", "name", "provider", "external_reference"],
        "form_fields": ["application", "stage", "configuration", "assessment_key", "name", "provider", "assessment_type", "passing_score", "assessment_url", "external_reference"],
        "select_related": ["company", "application__candidate", "application__job_position", "stage", "configuration"],
        "workflow": {
            "assign": {"label": "Assign", "from": ["queued"], "to": "assigned", "handler": transition_recruitment_assessment},
            "submit": {"label": "Submit Result", "from": ["assigned", "in_progress"], "to": "submitted", "handler": transition_recruitment_assessment, "score_label": "Score"},
            "retry": {"label": "Retry", "from": ["failed", "cancelled"], "to": "queued", "handler": transition_recruitment_assessment},
            "cancel": {"label": "Cancel", "from": ["queued", "assigned", "in_progress"], "to": "cancelled", "handler": transition_recruitment_assessment},
        },
        "workflow_handler_receives_action": True,
        "workflow_locked_statuses": {"submitted", "passed", "failed", "cancelled"},
        "deletable": False,
    },
})
