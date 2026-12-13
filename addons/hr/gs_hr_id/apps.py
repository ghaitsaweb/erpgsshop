from django.apps import AppConfig


class GSHRIndonesiaConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.hr.gs_hr_id"
    label = "gs_hr_id"
    verbose_name = "GS HR Indonesia"

    def ready(self):
        from modules.hr.access import register_hr_access_extension
        from modules.hr.payroll_hooks import register_payroll_extension_hook
        from modules.hr.payroll_ui_extensions import register_payslip_ui_extension
        from core.entity_detail_extensions import register_entity_detail_extension

        from .entity_config import ENTITY_CONFIG
        from .employee_ui import employee_indonesia_detail_context
        from .payroll_ui import payslip_indonesia_detail_context
        from .services import (
            apply_indonesia_tax,
            create_indonesia_tax_snapshots,
            settle_indonesia_annual_tax,
            validate_indonesia_tax_preflight,
        )
        from .workspace import register_hr_indonesia_workspace

        register_payroll_extension_hook("gs_hr_id", "pre_preview", validate_indonesia_tax_preflight)
        register_payroll_extension_hook("gs_hr_id", "calculate_batch", apply_indonesia_tax)
        register_payroll_extension_hook("gs_hr_id", "generated_batch", create_indonesia_tax_snapshots)
        register_payroll_extension_hook("gs_hr_id", "before_approve", settle_indonesia_annual_tax)
        entities = set(ENTITY_CONFIG)
        register_hr_access_extension(
            "gs_hr_id",
            payroll_entities=entities,
            scoped_entities=entities,
            global_models={
                "taxptkp", "taxptkpdaily", "taxtercategory", "taxterrate", "indonesiataxbracket",
                "taxfacility", "taxdocument", "taxobjectcode", "taxspttype", "taxsptcategory",
                "pesangontaxbracket",
            },
            model_scope_lookups={
                "payslipindonesiataxsnapshot": ("payslip__employee_id", "employee"),
                "payslipnaturasnapshot": ("employee_id", "employee"),
                "generatedspt": ("company_id", "company"),
                "generatedsptversion": ("generated_spt__company_id", "company"),
                "salarycomponentindonesiataxmapping": ("component__company_id", "company"),
                "taxnaturacategory": ("company_id", "company_or_global"),
                "indonesiacoretaxidentity": ("company_id", "company"),
                "payrollbanktransfersourceaccount": ("company_id", "company"),
                "payrollbanktransferexport": ("company_id", "company"),
                "payrollbanktransferexportline": ("export__company_id", "company"),
                "pesangonupmksetting": ("company_id", "company"),
                "pesangonsettingline": ("setting__company_id", "company"),
                "upmksettingline": ("setting__company_id", "company"),
                "pesangonterminationfactor": ("company_id", "company"),
                "pesangonpayslip": ("company_id", "company"),
                "pesangonpayslipline": ("payslip__company_id", "company"),
                "pesangontaxbracketline": ("payslip__company_id", "company"),
                "pesangoncalculationversion": ("payslip__company_id", "company"),
                "pesangonoverridelog": ("payslip__company_id", "company"),
            },
        )
        register_payslip_ui_extension(
            "gs_hr_id",
            context_provider=payslip_indonesia_detail_context,
            tabs=(
                {
                    "key": "indonesia-tax",
                    "label": "Tax Information",
                    "template": "gs_hr_id/payslip_tax_information.html",
                    "visibility_key": "indonesia_tax_snapshot",
                },
                {
                    "key": "annual-tax",
                    "label": "Annual Tax Summary",
                    "template": "gs_hr_id/payslip_annual_tax_summary.html",
                    "visibility_key": "indonesia_tax_summary",
                },
            ),
        )
        register_entity_detail_extension(
            "gs_hr_id",
            "employees",
            employee_indonesia_detail_context,
        )
        register_hr_indonesia_workspace()
