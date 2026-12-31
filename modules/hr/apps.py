from django.apps import AppConfig
from django.db.models.signals import post_migrate
from django.db.models.signals import post_save
from django.utils import timezone


class HRConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.hr"
    label = "gsshop_hr"
    verbose_name = "GSSHOP Human Resources"

    def ready(self):
        from core.models import Attendance, Company
        from modules.apphub.workflow_hooks import register_after_workflow_hook

        from .approval import register_hr_approval_adapters
        from .attendance_engine import ensure_default_attendance_statuses
        from .pivots import register_hr_pivots
        from .payroll_documents import register_hr_payroll_reports
        from .recruitment_documents import offer_letter_detail_context
        from .recruitment_views import candidate_detail_context
        from . import intelligence as _hr_intelligence_registration
        from .schedules import register_hr_beat_schedule
        from .security import ensure_hr_roles
        from core.entity_detail_extensions import register_entity_detail_extension
        from .overtime import flag_overtime_for_attendance_change
        from .interview_notifications import interview_created_notification_hook
        from .models import EmployeeLoanRequest, RecruitmentInterview
        from .models import RecruitmentApplication
        from .models import CashAdvance, TravelRequest
        from .recruitment_pipeline import initialize_recruitment_application
        from .employee_finance import _record_loan_history
        from .workspace import (
            register_hr_attendance_workspace,
            register_hr_leave_workspace,
            register_hr_lifecycle_workspace,
            register_hr_payroll_workspace,
            register_hr_recruitment_workspace,
        )

        register_hr_approval_adapters()
        register_hr_pivots()
        register_hr_payroll_reports()
        register_hr_beat_schedule()
        register_hr_lifecycle_workspace()
        register_hr_attendance_workspace()
        register_hr_leave_workspace()
        register_hr_payroll_workspace()
        register_hr_recruitment_workspace()

        def sync_employee_finance_workflow(*, instance, action, actor):
            del actor
            if isinstance(instance, TravelRequest):
                target = {
                    "submit": TravelRequest.WorkflowState.WAITING_APPROVAL,
                    "approve": TravelRequest.WorkflowState.CONFIRMED,
                    "reject": TravelRequest.WorkflowState.REJECTED,
                    "cancel": TravelRequest.WorkflowState.CANCELLED,
                }.get(action)
                if target and instance.workflow_state != target:
                    instance.workflow_state = target
                    update_fields = ["workflow_state", "updated_at"]
                    if action == "approve":
                        instance.approved_at = timezone.now()
                        update_fields.append("approved_at")
                    instance.save(update_fields=update_fields)
            elif isinstance(instance, CashAdvance):
                target = {
                    "submit": CashAdvance.WorkflowState.WAITING_APPROVAL,
                    "approve": CashAdvance.WorkflowState.CONFIRMED,
                    "reject": CashAdvance.WorkflowState.REJECTED,
                    "cancel": CashAdvance.WorkflowState.REJECTED,
                }.get(action)
                if target and instance.workflow_state != target:
                    instance.workflow_state = target
                    instance.save(update_fields=["workflow_state", "updated_at"])

        register_after_workflow_hook(
            "gsshop_hr.travelrequest",
            "submit",
            sync_employee_finance_workflow,
        )
        register_after_workflow_hook(
            "gsshop_hr.travelrequest",
            "approve",
            sync_employee_finance_workflow,
        )
        register_after_workflow_hook(
            "gsshop_hr.travelrequest",
            "reject",
            sync_employee_finance_workflow,
        )
        register_after_workflow_hook(
            "gsshop_hr.travelrequest",
            "cancel",
            sync_employee_finance_workflow,
        )
        register_after_workflow_hook(
            "gsshop_hr.cashadvance",
            "submit",
            sync_employee_finance_workflow,
        )
        register_after_workflow_hook(
            "gsshop_hr.cashadvance",
            "approve",
            sync_employee_finance_workflow,
        )
        register_after_workflow_hook(
            "gsshop_hr.cashadvance",
            "reject",
            sync_employee_finance_workflow,
        )
        register_after_workflow_hook(
            "gsshop_hr.cashadvance",
            "cancel",
            sync_employee_finance_workflow,
        )
        register_entity_detail_extension(
            "gsshop_hr_recruitment",
            "candidates",
            candidate_detail_context,
        )
        register_entity_detail_extension(
            "gsshop_hr_recruitment_offer_letters",
            "recruitment-offer-letters",
            offer_letter_detail_context,
        )
        post_save.connect(
            ensure_default_attendance_statuses,
            sender=Company,
            dispatch_uid="gsshop_hr.ensure_default_attendance_statuses",
        )
        post_save.connect(
            flag_overtime_for_attendance_change,
            sender=Attendance,
            dispatch_uid="gsshop_hr.flag_overtime_for_attendance_change",
        )
        post_save.connect(
            interview_created_notification_hook,
            sender=RecruitmentInterview,
            dispatch_uid="gsshop_hr.interview_created_notification_hook",
        )
        def initialize_recruitment_application_stage(sender, instance, created, **_kwargs):
            if created:
                initialize_recruitment_application(instance)

        post_save.connect(
            initialize_recruitment_application_stage,
            sender=RecruitmentApplication,
            dispatch_uid="gsshop_hr.initialize_recruitment_application_stage",
        )

        def initialize_employee_loan_history(sender, instance, created, **_kwargs):
            if created:
                _record_loan_history(instance, "", "created", None)

        post_save.connect(
            initialize_employee_loan_history,
            sender=EmployeeLoanRequest,
            dispatch_uid="gsshop_hr.initialize_employee_loan_history",
        )
        post_migrate.connect(ensure_hr_roles, sender=self, dispatch_uid="gsshop_hr.ensure_roles")
