from django.apps import AppConfig


class GSHRAccountingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.hr.gs_hr_accounting"
    label = "gs_hr_accounting"
    verbose_name = "GS HR Accounting"

    def ready(self):
        from core.entity_detail_extensions import register_entity_detail_extension
        from modules.hr.payroll_hooks import register_payroll_hook

        from .payroll_ui import (
            payroll_disbursement_accounting_detail_context,
            payroll_run_accounting_detail_context,
        )
        from .services import approve_payroll_accrual, confirm_disbursement, prepare_disbursement
        from .workspace import register_hr_accounting_workspace

        register_payroll_hook("gs_hr_accounting", "approve", approve_payroll_accrual)
        register_payroll_hook("gs_hr_accounting", "prepare_disbursement", prepare_disbursement)
        register_payroll_hook("gs_hr_accounting", "disburse", confirm_disbursement)
        register_entity_detail_extension(
            "gs_hr_accounting",
            "payroll-runs",
            payroll_run_accounting_detail_context,
        )
        register_entity_detail_extension(
            "gs_hr_accounting",
            "payroll-disbursements",
            payroll_disbursement_accounting_detail_context,
        )
        register_hr_accounting_workspace()
